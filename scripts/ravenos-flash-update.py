#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
"""RavenOS: do the boards need flashing after a Klipper update, and flash them all (Q101).

A Klipper update either needs the boards flashed or it doesn't. Klipper only refuses a board when the protocol
between the Pi and the board changed: the commands, responses, enumerations and constants declared in the firmware
source (DECL_COMMAND, sendf, ...) or the tools that build that list. Each board reports the Klipper commit its
firmware was built from ("v0.14.0-8-gf7e0207c4"), so we diff exactly those parts between the board's commit and the
new Klipper.

When flashing is needed, nothing is flashed yet: the state file says so, Moonraker's ravenos part puts it under
Mainsail's bell, and the RavenOS "Flash boards" page and the app ask "Start / Cancel". Start flashes EVERY board in the
printer's config (main board, boards 2-4, toolboards, add-on boards, CAN boards) from its saved
RavenOS/firmware/<role>.config, and rebuilds the Pi's klipper_mcu. A board
that can't be done automatically stays on the notification with what to do. Never during a print.

  check [--mark] [--klipper DIR] [--rev REV] [--versions v1,v2]
        exit 0 = flash needed, 1 = not needed, 2 = can't tell. --mark writes the "needed" state when needed.
  mark-protocol-error   Klipper refused a board: write the "needed" state (Moonraker's ravenos part calls this)
  save-versions         remember the boards' firmware versions (Klipper must be ready)
  plan                  print the boards that would be flashed (JSON)
  start [--only role,role]   root: flash (waits while a print runs). Runs itself under systemd-run, so it survives
                        Moonraker and the caller going away.
  cancel | close        user pressed Cancel / closed the "done" notification

State: RavenOS/firmware/flash-state.json (git-ignored, owned by the printer's user).
"""
import argparse
import datetime
import json
import os
import pwd
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

SCRIPTS = os.path.dirname(os.path.realpath(__file__))
RAVENOS = os.path.dirname(SCRIPTS)
FIRMWARE = os.path.join(RAVENOS, "firmware")
STATE = os.path.join(FIRMWARE, "flash-state.json")
VERSIONS = os.path.join(FIRMWARE, "board-versions.json")
FLASH_SH = os.path.join(SCRIPTS, "ravenos-flash.sh")
OWNER = pwd.getpwuid(os.stat(RAVENOS).st_uid)
HOME = OWNER.pw_dir
KLIPPER = os.path.join(HOME, "klipper")
MOONRAKER = os.environ.get("MOONRAKER_URL", "http://127.0.0.1:7125")
UNIT = "ravenos-flash-update"

PROTOCOL_LINE = re.compile(r"\b(DECL_COMMAND(_FLAGS)?|DECL_ENUMERATION(_RANGE)?|DECL_CONSTANT(_STR)?|sendf)\s*\(")
PROTOCOL_FILES = ["scripts/buildcommands.py", "klippy/msgproto.py", "src/command.h", "src/command.c"]
ACTIVE = ("needed", "waiting", "flashing", "manual", "cancelled")


# ---------- small helpers ----------
def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def git(*args, klipper=KLIPPER):
    # safe.directory: run as root on the user's repo
    return subprocess.run(["git", "-c", "safe.directory=*", "-C", klipper, *args],
                          capture_output=True, text=True, check=False)


def moonraker(path, timeout=5):
    try:
        with urllib.request.urlopen(MOONRAKER + path, timeout=timeout) as r:
            return json.load(r)["result"]
    except Exception:
        return None


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)
    if os.geteuid() == 0:
        for p in (path, os.path.dirname(path)):
            os.chown(p, OWNER.pw_uid, OWNER.pw_gid)


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def commit_of(version):
    m = re.search(r"-g([0-9a-f]{7,40})", version or "")
    return m.group(1) if m else None


def klipper_version(rev="HEAD", klipper=KLIPPER):
    # git refuses --dirty together with a commit name: --dirty only for the working tree (HEAD)
    args = ["--dirty"] if rev == "HEAD" else [rev]
    return git("describe", "--always", "--tags", "--long", *args, klipper=klipper).stdout.strip()


def is_klipper_fw(version):
    """Klipper firmware reports "v0.14.0-…"; Beacon reports "Beacon 2.1.0" and has its own updater."""
    return bool(re.match(r"v\d+\.\d+", version or ""))


# ---------- the check ----------
def live_versions():
    """{mcu object: mcu_version} from a running Klipper, or None."""
    res = moonraker("/printer/objects/list")
    objs = [o for o in (res or {}).get("objects", []) if o == "mcu" or o.startswith("mcu ")]
    if not objs:
        return None
    q = "&".join("%s=mcu_version" % urllib.parse.quote(o) for o in objs)
    st = (moonraker("/printer/objects/query?" + q) or {}).get("status", {})
    out = {o: st.get(o, {}).get("mcu_version") for o in objs}
    return {k: v for k, v in out.items() if v} or None


def protocol_changes(klipper, old, new):
    """Protocol lines/files that differ between two commits, or None if old is unknown."""
    if git("cat-file", "-e", old + "^{commit}", klipper=klipper).returncode != 0:
        return None
    changes = ["%s changed" % f for f in
               git("diff", "--name-only", old, new, "--", *PROTOCOL_FILES, klipper=klipper).stdout.split()]
    current = ""
    for line in git("diff", "-U0", old, new, "--", "src/", klipper=klipper).stdout.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
        elif line[:1] in "+-" and not line.startswith(("+++", "---")) and PROTOCOL_LINE.search(line):
            changes.append("%s: %s" % (current, line[:120]))
    return changes


def cmd_check(a):
    if a.versions:
        versions = {"board%d" % i: v for i, v in enumerate(a.versions.split(","))}
    else:
        versions = live_versions()
        if versions:
            write_json(VERSIONS, versions)
        else:
            versions = read_json(VERSIONS)
            if versions:
                print("Klipper isn't running; using the board versions saved last time.")
    if not versions:
        print("Can't tell: no board versions known (Klipper hasn't connected to the boards yet).")
        return 2
    new = git("rev-parse", "--short", a.rev, klipper=a.klipper).stdout.strip()
    need, unknown, old_versions = [], [], set()
    for name, version in sorted(versions.items()):
        if not is_klipper_fw(version):
            print("%s: %s isn't Klipper firmware, not ours to flash." % (name, version))
            continue
        old = commit_of(version)
        changes = protocol_changes(a.klipper, old, a.rev) if old else None
        if changes is None:
            unknown.append(name)
            print("%s: firmware %s isn't from this Klipper's history; can't tell." % (name, version))
        elif changes:
            need.append(name)
            old_versions.add(version)
            print("%s: firmware %s -> Klipper %s changed the board protocol, flash needed:" % (name, version, new))
            for c in changes[:8]:
                print("    " + c)
        else:
            print("%s: firmware %s works with Klipper %s (protocol unchanged), no flash." % (name, version, new))
    if need:
        if a.mark:
            mark_needed(", ".join(sorted(old_versions)), klipper_version(a.rev, a.klipper), "update")
        return 0
    return 2 if unknown else 1


def mark_needed(old, new, why):
    st = read_json(STATE) or {}
    if st.get("state") in ("waiting", "flashing"):
        return
    write_json(STATE, {"state": "needed", "why": why, "from": old, "to": new, "since": now(),
                       "boards": plan(), "log": []})
    print("Marked: boards need flashing (%s)." % why)


def cmd_mark_protocol_error(_a):
    st = read_json(STATE) or {}
    if st.get("state") in ACTIVE:
        return 0
    saved = read_json(VERSIONS) or {}
    mark_needed(", ".join(sorted({v for v in saved.values() if is_klipper_fw(v)})) or "unknown", klipper_version(), "protocol-error")
    return 0


def cmd_save_versions(_a):
    v = live_versions()
    if not v:
        return 1
    write_json(VERSIONS, v)
    return 0


# ---------- the plan: every Klipper board in the printer's config ----------
def by_id_serial(dev):
    """'/dev/RatOS/x' or '/dev/serial/by-id/usb-Klipper_<chip>_<serial>-if00' → (<serial>, <chip>) or (None, None)."""
    try:
        real = os.path.realpath(dev)
        for n in sorted(os.listdir("/dev/serial/by-id")):
            if os.path.realpath(os.path.join("/dev/serial/by-id", n)) == real:
                m = re.match(r"usb-Klipper_([a-z0-9]+)_([A-Za-z0-9_-]+)-if00$", n)
                if m:
                    return m.group(2), m.group(1)
    except OSError:
        pass
    return None, None


def saved_settings(path):
    out = {}
    try:
        with open(path) as f:
            for line in f:
                m = re.match(r'^(CONFIG_[A-Z0-9_]+)="?([^"\n]*)"?$', line.strip())
                if m:
                    out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def dfu_count():
    """Boards waiting in STM32 DFU or RP2040 BOOT mode."""
    out = subprocess.run(["lsusb"], capture_output=True, text=True, check=False).stdout
    return len(re.findall(r"ID (0483:df11|2e8a:0003)\b", out))


def label(role):
    if role == "mcu":
        return "Main board"
    m = re.match(r"toolboard_t(\d+)$", role)
    if m:
        return "Toolhead T" + m.group(1)
    m = re.match(r"mcu_b(\d+)$", role)
    if m:
        return "Board " + m.group(1)
    m = re.match(r"(vivid|buffer)(?:_(\d+))?$", role)
    if m:  # BTT ViViD add-on: [mcu vivid] / [mcu buffer_2]
        return "ViViD %s%s" % (m.group(2) or "1", " buffer" if m.group(1) == "buffer" else "")
    return role.replace("_", " ").capitalize()


def order(b):
    """Main board always first (user 2026-12-08), then toolboards, add-ons, boards 2-4, This Pi last."""
    r = b["role"]
    if b["how"] == "host":
        return (4, r)
    if r == "mcu":
        return (-1, r)
    if r.startswith("mcu_b"):
        return (2, r)
    if r.startswith("toolboard_t"):
        return (0, "".join(chr(255 - ord(c)) for c in r))  # T1 before T0 (the Q102 order)
    return (1, r)


def plan():
    cfg = moonraker("/printer/objects/query?configfile=settings")
    settings = ((cfg or {}).get("status", {}).get("configfile", {}) or {}).get("settings") or {}
    boards = []
    for sec, s in settings.items():
        if sec != "mcu" and not sec.startswith("mcu "):
            continue
        role = "mcu" if sec == "mcu" else sec[4:]
        serial, uuid = s.get("serial") or "", s.get("canbus_uuid") or ""
        saved = os.path.join(FIRMWARE, role + ".config")
        b = {"role": role, "section": sec, "name": label(role), "status": "todo", "step": "", "pct": None}
        if serial.startswith("/tmp/klipper_host"):
            b.update(how="host", name="This Pi", what="klipper_mcu (Linux process, rebuilt)")
            if not os.path.exists("/usr/local/bin/klipper_mcu"):
                b.update(how="none", error="klipper_mcu isn't installed on this Pi")
        elif uuid:
            iface = s.get("canbus_interface") or "can0"
            b.update(how="can", uuid=uuid, iface=iface, what="CAN " + uuid)
            if saved_settings(saved).get("CONFIG_USBCANBUS") == "y":
                # the USB-to-CAN bridge: over its USB cable, through Katapult (put on when it isn't there yet)
                b.update(how="bridge", what="USB-to-CAN bridge " + uuid)
                if not os.path.exists("/sys/class/net/" + iface) and dfu_count() == 1:
                    b.update(how="bridge-dfu", what="USB-to-CAN bridge, in DFU mode")
        elif serial:
            sid, chip = by_id_serial(serial)
            conf = saved_settings(saved)
            chip = chip or conf.get("CONFIG_MCU")
            b.update(how="usb", usb=sid, what="%s · USB" % (chip or os.path.basename(serial)))
            if not sid:
                # not running Klipper on USB: fine when it is the one board waiting in DFU mode ("Try again")
                sid = conf.get("CONFIG_USB_SERIAL_NUMBER")
                if sid and dfu_count() == 1:
                    b.update(how="dfu", usb=sid, what="%s · USB, in DFU mode" % (chip or "board"))
                else:
                    b.update(how="none", error="It isn't on the Pi's USB running Klipper. Check its USB cable, or "
                                               "put it into DFU mode and press Try again.")
        else:
            b.update(how="none", error="No serial or CAN UUID in its config section [%s]." % sec)
        if b["how"] in ("usb", "dfu", "can") and not os.path.exists(saved):
            b.update(how="none", error="No saved firmware settings for it yet: flash it once from the RavenOS "
                                      "Configurator (Board preparation), then it's done automatically.")
        if b["how"] == "none":
            b["status"] = "failed"
        boards.append(b)
    if not settings:
        return []
    return sorted(boards, key=order)


def cmd_plan(_a):
    print(json.dumps(plan(), indent=1))
    return 0


# ---------- flashing ----------
def printer_state():
    st = moonraker("/printer/objects/query?print_stats=state")
    return ((st or {}).get("status", {}).get("print_stats") or {}).get("state")


class Run:
    def __init__(self, st):
        self.st = st

    def save(self):
        write_json(STATE, self.st)

    def log(self, line):
        self.st.setdefault("log", []).append(line)
        self.st["log"] = self.st["log"][-60:]

    def sh(self, b, *args, step=None):
        """ravenos-flash.sh <args>, output into the state (step text and % for the board)."""
        if step:
            b["step"] = step
            self.save()
        p = subprocess.Popen(["bash", FLASH_SH, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, bufsize=1)
        last = ""
        buf = ""
        while True:
            ch = p.stdout.read(1)
            if not ch:
                break
            if ch in "\r\n":
                line = buf.strip()
                buf = ""
                if not line:
                    continue
                m = re.findall(r"(\d{1,3})\s?%", line)
                if m:
                    b["pct"] = min(100, int(m[-1]))
                if ch == "\n" or not m:
                    self.log("%s: %s" % (b["name"], line))
                    last = line
                self.save()
            else:
                buf += ch
        rc = p.wait()
        if rc != 0:
            raise RuntimeError(re.sub(r"^ERROR:\s*", "", last) or "failed (exit %d)" % rc)

    def workdir(self):
        return subprocess.run(["sudo", "-u", OWNER.pw_name, "mktemp", "-d", "/tmp/ravenos-flash.XXXXXXXX"],
                              capture_output=True, text=True, check=True).stdout.strip()

    def flash(self, b):
        t0 = time.time()
        b.update(status="running", error=None, pct=None)
        self.save()
        d = self.workdir()
        try:
            if b["how"] == "host":
                self.sh(b, "host-mcu", d, step="Rebuilding klipper_mcu…")
            else:
                subprocess.run(["sudo", "-u", OWNER.pw_name, "cp", os.path.join(FIRMWARE, b["role"] + ".config"),
                                os.path.join(d, "seed.config")], check=True)
                self.sh(b, "build", d, step="Building firmware…")
                b["pct"] = None
                if b["how"] == "usb":
                    self.sh(b, "flash-usb", d, b["usb"], b["role"], step="Flashing firmware…")
                elif b["how"] == "dfu":
                    self.sh(b, "flash-dfu", d, b["usb"], b["role"], step="Flashing firmware (DFU mode)…")
                elif b["how"] == "bridge":
                    self.sh(b, "flash-bridge", d, b["role"], "can", b["iface"], b["uuid"], step="Flashing firmware…")
                elif b["how"] == "bridge-dfu":
                    self.sh(b, "flash-bridge", d, b["role"], "dfu", step="Flashing firmware (DFU mode)…")
                else:
                    self.sh(b, "can-flash", d, b["iface"], b["uuid"], b["role"], step="Flashing firmware over CAN…")
            b.update(status="done", step="", pct=None, seconds=round(time.time() - t0))
        except Exception as e:  # noqa: BLE001 - every failure ends up on the notification
            b.update(status="failed", step="", pct=None, error=str(e))
        finally:
            subprocess.run(["bash", FLASH_SH, "clean", d], capture_output=True, check=False)
            self.save()


def cmd_start(a):
    if os.geteuid() != 0:
        print("Please run as root", file=sys.stderr)
        return 1
    if os.environ.get("RAVENOS_FLASH_UNIT") != "1":
        # detach: a transient root service, so it carries on when Moonraker or the SSH session goes away
        if subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0:
            print("Already running.")
            return 0
        args = ["systemd-run", "--unit=" + UNIT, "--collect", "--quiet", "--setenv=RAVENOS_FLASH_UNIT=1",
                sys.executable, "-I", os.path.realpath(__file__), "start"]
        if a.only:
            args += ["--only", a.only]
        return subprocess.run(args).returncode

    st = read_json(STATE) or {"state": "needed", "from": "", "to": klipper_version(), "since": now(), "log": []}
    boards = plan() or st.get("boards") or []
    only = set(a.only.split(",")) if a.only else None
    if only is None and st.get("state") == "manual":
        # "Try again": only the boards that aren't done yet
        only = {b["role"] for b in st.get("boards", []) if b.get("status") != "done"}
    done_before = {b["role"]: b for b in st.get("boards", []) if b.get("status") == "done"}
    todo = []
    for b in boards:
        if b["how"] == "none":
            continue  # stays "failed" with its reason
        if only is not None and b["role"] not in only:
            if b["role"] in done_before:
                b.update(done_before[b["role"]])
            continue
        todo.append(b)
    st["boards"] = boards
    run = Run(st)

    while printer_state() in ("printing", "paused"):
        if st.get("state") != "waiting":
            st["state"] = "waiting"
            run.log("A print is running: flashing starts when it has finished.")
            run.save()
        time.sleep(15)
        cur = read_json(STATE) or {}
        if cur.get("state") == "cancelled":
            return 0

    st.update(state="flashing", started=now())
    run.log("Flashing every board for Klipper %s." % st.get("to", ""))
    run.save()
    subprocess.run(["systemctl", "stop", "klipper"], check=False)
    try:
        for b in todo:
            run.flash(b)
    finally:
        subprocess.run(["systemctl", "start", "klipper"], check=False)

    if all(b["status"] == "done" for b in boards):
        # the boards now run the Pi's Klipper; remember that, so the check can't fire on stale versions
        to = st.get("to") or klipper_version()
        write_json(VERSIONS, {b["section"]: to for b in boards})
        ready = False
        for _ in range(45):
            info = moonraker("/printer/info") or {}
            if info.get("state") == "ready":
                ready = True
                break
            time.sleep(2)
        st["state"] = "done" if ready else "manual"
        if not ready:
            info = moonraker("/printer/info") or {}
            run.log("Klipper didn't get ready: %s" % (info.get("state_message") or "no answer").strip())
            st["klipper_error"] = (info.get("state_message") or "").strip()
    else:
        st["state"] = "manual"
    st["finished"] = now()
    run.save()
    return 0 if st["state"] == "done" else 1


def cmd_cancel(_a):
    st = read_json(STATE)
    if not st or st.get("state") == "flashing":
        return 1
    st["state"] = "cancelled"
    write_json(STATE, st)
    return 0


def cmd_close(_a):
    st = read_json(STATE)
    if st and st.get("state") == "done":
        os.remove(STATE)
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--klipper", default=KLIPPER)
    c.add_argument("--rev", default="HEAD", help="the Klipper the boards must work with")
    c.add_argument("--versions", help="comma-separated board versions (testing)")
    c.add_argument("--mark", action="store_true", help="write the 'needed' state when flashing is needed")
    s = sub.add_parser("start")
    s.add_argument("--only", help="comma-separated roles")
    for n in ("mark-protocol-error", "save-versions", "plan", "cancel", "close"):
        sub.add_parser(n)
    a = ap.parse_args()
    return {"check": cmd_check, "mark-protocol-error": cmd_mark_protocol_error, "save-versions": cmd_save_versions,
            "plan": cmd_plan, "start": cmd_start, "cancel": cmd_cancel, "close": cmd_close}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Installs any Klipper add-on from our library (design-hardware-profiler §3.6a): a stepper driver's (the TMC4671) or an
# MMU/MCU unit's (the ViViD). The app sends the library entry as JSON on stdin; this script knows no add-on by name.
#
#   ravenos-addon.py install|status|remove < addon.json
#
# addon.json = the library's add-on ({name, repo, branch, files, moonrakerFiles, moonraker, configFolder, serialFile})
# plus, for an add-on added by its GitHub link, "requirements" (a pip file in the repo, installed into Klipper's Python
# environment) and "linkFolders" (a folder in files is linked as one folder),
# plus "boards": [{"mcu": "vivid", "usbName": "vivid"}] for a unit's boards (serial lines filled after flashing).
#
# install: clone ~/<name> at its branch, link the files into klippy/extras (a folder entry "klippy/extras/mms/" →
#          every .py inside, kept in extras/mms/) and Moonraker's components, hidden from both git trees; add each
#          Moonraker section the maker writes (only when missing); copy the maker's config folder to config/<to> only
#          when it isn't there (the user's own settings are never overwritten); fill each board's serial: line inside
#          [mcu <name>] when exactly one flashed board with that USB name is on USB.
# remove:  undo all of it except the config folder (the user's).
#
# Last line: "ravenos-addon: <name> installed" (changed, Klipper must restart) / "… already installed" /
# "… removed" / "… not installed". Runs as the printer user (no root). Errors: exit 1 with the reason as the last line.
import glob
import json
import os
import re
import shutil
import subprocess
import sys

HOME = os.path.expanduser("~")
KLIPPER = os.path.join(HOME, "klipper")
EXTRAS = os.path.join(KLIPPER, "klippy", "extras")
MOON = os.path.join(HOME, "moonraker")
COMPONENTS = os.path.join(MOON, "moonraker", "components")
CONFIG = os.path.join(HOME, "printer_data", "config")
CONF = os.path.join(CONFIG, "moonraker.conf")
SERIALS = os.environ.get("serial_dir", "/dev/serial/by-id")

changed = False


def say(msg, err=False):
    print("ravenos-addon: " + msg, file=sys.stderr if err else sys.stdout, flush=True)


def fail(msg):
    say(msg, err=True)
    sys.exit(1)


SAFE_PATH = re.compile(r"^(?!/)(?!.*\.\.)[\w./-]+$")


def load():
    try:
        a = json.load(sys.stdin)
    except ValueError:
        fail("the add-on description isn't valid JSON")
    for k in ("name", "repo", "branch", "moonraker"):
        if not isinstance(a.get(k), str) or not a[k]:
            fail("the add-on description has no " + k)
    if not re.match(r"^[\w.-]+$", a["name"]) or a["name"] in (".", ".."):
        fail("bad add-on name")
    if not re.match(r"^https://[\w.-]+/[\w./-]+$", a["repo"]) or not re.match(r"^[\w./-]+$", a["branch"]):
        fail("bad repository or branch")
    for p in a.get("files", []) + a.get("moonrakerFiles", []):
        if not SAFE_PATH.match(p):
            fail("bad path in the add-on: " + p)
    cf = a.get("configFolder")
    if cf and (not SAFE_PATH.match(cf.get("from", "")) or not re.match(r"^[\w.-]+$", cf.get("to", ""))):
        fail("bad config folder")
    if a.get("requirements") and not SAFE_PATH.match(a["requirements"]):
        fail("bad requirements file")
    if a.get("serialFile") and not SAFE_PATH.match(a["serialFile"]):
        fail("bad serial file")
    for b in a.get("boards", []):
        if not re.match(r"^[a-z][a-z0-9_]{0,40}$", b.get("mcu", "")) or not re.match(r"^[a-z][a-z0-9]{0,30}$", b.get("usbName", "")):
            fail("bad board in the add-on")
    return a


def clone_dir(a):
    return os.path.join(HOME, a["name"])


def exclude(repo_dir, line, add):
    """Hide our links from a git tree (or take the line out again)."""
    ex = os.path.join(repo_dir, ".git", "info", "exclude")
    if not os.path.isdir(os.path.join(repo_dir, ".git")):
        return
    lines = open(ex).read().splitlines() if os.path.exists(ex) else []
    if add and line not in lines:
        lines.append(line)
    elif not add and line in lines:
        lines = [x for x in lines if x != line]
    else:
        return
    os.makedirs(os.path.dirname(ex), exist_ok=True)
    with open(ex, "w") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))


def klipper_links(a):
    """(source in the clone, link in klippy/extras, exclude line) for every Klipper file the add-on brings."""
    src_root = clone_dir(a)
    out = []
    for entry in a.get("files", []):
        if entry.endswith("/") and a.get("linkFolders"):
            name = os.path.basename(entry.rstrip("/"))
            out.append((os.path.join(src_root, entry.rstrip("/")), os.path.join(EXTRAS, name), "klippy/extras/" + name))
        elif entry.endswith("/"):
            folder = os.path.join(src_root, entry.rstrip("/"))
            dst_root = os.path.join(EXTRAS, os.path.basename(entry.rstrip("/")))
            line = "klippy/extras/%s/" % os.path.basename(entry.rstrip("/"))
            if not os.path.isdir(folder):
                out.append((folder, dst_root, line))
                continue
            for d, dirs, files in os.walk(folder):
                dirs[:] = [x for x in dirs if x != "__pycache__"]
                for f in sorted(files):
                    if f.endswith(".py"):
                        rel = os.path.relpath(os.path.join(d, f), folder)
                        out.append((os.path.join(d, f), os.path.join(dst_root, rel), line))
        else:
            out.append((os.path.join(src_root, entry), os.path.join(EXTRAS, os.path.basename(entry)), "klippy/extras/" + os.path.basename(entry)))
    return out


def moonraker_links(a):
    return [(os.path.join(clone_dir(a), p), os.path.join(COMPONENTS, os.path.basename(p)), "moonraker/components/" + os.path.basename(p)) for p in a.get("moonrakerFiles", [])]


def ours(link, src):
    return os.path.islink(link) and os.path.realpath(link) == os.path.realpath(src)


def foreign(link, d):
    """A working link that belongs to something else (RavenOS's own modules, another add-on)."""
    return os.path.islink(link) and os.path.exists(link) and not os.path.realpath(link).startswith(os.path.realpath(d) + os.sep)


def requirements(a):
    """pip packages into Klipper's environment; noted in the clone, so the same file isn't installed again."""
    global changed
    if not a.get("requirements"):
        return
    d = clone_dir(a)
    req = os.path.join(d, a["requirements"])
    if not os.path.isfile(req):
        fail("the add-on has no " + a["requirements"])
    text = open(req).read()
    note = os.path.join(d, ".git", "ravenos-requirements")
    if os.path.exists(note) and open(note).read() == text:
        return
    say("installing its Python packages, this can take a while")
    r = subprocess.run([os.path.join(HOME, "klippy-env", "bin", "pip"), "install", "-q", "--disable-pip-version-check", "-r", req], capture_output=True, text=True)
    if r.returncode != 0:
        fail("its Python packages didn't install: " + (r.stderr.strip().splitlines() or ["pip failed"])[-1])
    with open(note, "w") as f:
        f.write(text)
    changed = True


def sections(block):
    """The Moonraker block split into (header, text) per section, as the maker writes them."""
    out, cur = [], None
    for line in block.replace("\r", "").splitlines():
        m = re.match(r"^\[([^\]]+)\]\s*$", line)
        if m:
            cur = [m.group(1).strip(), [line]]
            out.append(cur)
        elif cur:
            cur[1].append(line)
    return [(h, "\n".join(t).rstrip() + "\n") for h, t in out]


def conf_has(header):
    return os.path.exists(CONF) and any(l.strip() == "[%s]" % header for l in open(CONF))


def drop_section(header):
    global changed
    if not conf_has(header):
        return
    out, skip = [], False
    for line in open(CONF).read().splitlines():
        if line.strip() == "[%s]" % header:
            skip = True
            continue
        if skip and re.match(r"^\[", line):
            skip = False
        if not skip:
            out.append(line)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).rstrip("\n") + "\n"
    with open(CONF, "w") as f:
        f.write(text)
    say("removed [%s] from moonraker.conf" % header)
    changed = True


def find_serial(usb):
    m = sorted(set(glob.glob(os.path.join(SERIALS, "usb-Klipper_*_%s-if*" % usb)) + glob.glob(os.path.join(SERIALS, "usb-Klipper_*_%s_*-if*" % usb))))
    if len(m) == 1:
        return "/dev/serial/by-id/" + os.path.basename(m[0])
    if not m:
        say("no flashed %s board on USB yet: its serial line stays as the maker ships it" % usb, err=True)
    else:
        say("%d %s boards on USB: set the serial line by hand" % (len(m), usb), err=True)
    return None


def set_serial(path_cfg, mcu, serial):
    global changed
    text = open(path_cfg).read().splitlines()
    out, inside, done = [], False, False
    for line in text:
        if line.strip() == "[mcu %s]" % mcu:
            inside = True
        elif re.match(r"^\[", line):
            inside = False
        if inside and re.match(r"^serial\s*:", line):
            new = "serial: " + serial
            if line.split("#")[0].strip() == new:
                done = True
                out.append(line)
                continue
            out.append(new)
            done = True
            say("set the %s board's serial in %s" % (mcu, os.path.relpath(path_cfg, CONFIG)))
            changed = True
            continue
        out.append(line)
    if not done:
        say("[mcu %s] has no serial line in %s" % (mcu, os.path.relpath(path_cfg, CONFIG)), err=True)
    with open(path_cfg, "w") as f:
        f.write("\n".join(out) + "\n")


def status(a):
    d = clone_dir(a)
    if not os.path.isdir(os.path.join(d, ".git")):
        return "missing"
    for src, link, _ in klipper_links(a) + moonraker_links(a):
        if not ours(link, src):
            return "missing"
    for h, _ in sections(a["moonraker"]):
        if not conf_has(h):
            return "missing"
    cf = a.get("configFolder")
    if cf and not os.path.isdir(os.path.join(CONFIG, cf["to"])):
        return "missing"
    return "installed"


def install(a):
    global changed
    d = clone_dir(a)
    if os.path.isdir(d):
        r = subprocess.run(["git", "-C", d, "remote", "get-url", "origin"], capture_output=True, text=True)
        have = r.stdout.strip().rstrip("/").removesuffix(".git")
        if have != a["repo"].rstrip("/").removesuffix(".git"):
            fail("%s is another copy (%s), not %s: move it away first" % (d, have or "no git", a["repo"]))
    else:
        say("downloading %s (%s)" % (a["repo"], a["branch"]))
        r = subprocess.run(["git", "clone", "-q", "--branch", a["branch"], a["repo"], d], capture_output=True, text=True)
        if r.returncode != 0:
            fail((r.stderr.strip().splitlines() or ["git clone failed"])[-1])
        changed = True
    if not os.path.isdir(EXTRAS):
        fail("no Klipper at " + KLIPPER)
    links = klipper_links(a)
    if not links:
        fail("the add-on links nothing into Klipper")
    requirements(a)
    n = 0
    for src, link, line in links:
        if not os.path.exists(src):
            fail("the add-on has no " + os.path.relpath(src, d))
        if os.path.exists(link) and not os.path.islink(link):
            fail("Klipper has its own %s, not replacing it" % os.path.relpath(link, KLIPPER))
        if foreign(link, d):
            fail("another add-on already has %s, not replacing it" % os.path.relpath(link, KLIPPER))
        if not ours(link, src):
            os.makedirs(os.path.dirname(link), exist_ok=True)
            if os.path.islink(link):
                os.remove(link)
            os.symlink(src, link)
            n += 1
        exclude(KLIPPER, line, True)
    if n:
        say("linked %d file%s into Klipper" % (n, "" if n == 1 else "s"))
        changed = True
    mlinks = moonraker_links(a)
    if mlinks and not os.path.isdir(COMPONENTS):
        fail("no Moonraker at " + MOON)
    for src, link, line in mlinks:
        if not os.path.exists(src):
            fail("the add-on has no " + os.path.relpath(src, d))
        if os.path.exists(link) and not os.path.islink(link):
            fail("Moonraker has its own %s, not replacing it" % os.path.basename(link))
        if not ours(link, src):
            if os.path.islink(link):
                os.remove(link)
            os.symlink(src, link)
            say("linked %s into Moonraker" % os.path.basename(link))
            changed = True
        exclude(MOON, line, True)
    if os.path.exists(CONF):
        for h, text in sections(a["moonraker"]):
            if not conf_has(h):
                with open(CONF, "a") as f:
                    f.write("\n" + text)
                say("added [%s] to moonraker.conf" % h)
                changed = True
    cf = a.get("configFolder")
    if cf:
        dst = os.path.join(CONFIG, cf["to"])
        if not os.path.isdir(dst):
            src = os.path.join(d, cf["from"])
            if not os.path.isdir(src):
                fail("the add-on has no " + cf["from"])
            shutil.copytree(src, dst)
            say("copied the maker's config to printer_data/config/" + cf["to"])
            changed = True
    sf = a.get("serialFile")
    if sf and os.path.exists(os.path.join(CONFIG, sf)):
        for b in a.get("boards", []):
            s = find_serial(b["usbName"])
            if s:
                set_serial(os.path.join(CONFIG, sf), b["mcu"], s)


def remove(a):
    global changed
    d = clone_dir(a)
    n = 0
    folders = set()
    for src, link, line in klipper_links(a) + moonraker_links(a):
        if os.path.islink(link) and (ours(link, src) or os.path.realpath(link).startswith(d + os.sep)):
            os.remove(link)
            n += 1
        if line.endswith("/"):
            folders.add(os.path.join(KLIPPER, line))
        exclude(MOON if line.startswith("moonraker/") else KLIPPER, line, False)
    for f in sorted(folders, key=len, reverse=True):
        if os.path.isdir(f):
            # bottom-up: a folder goes when only Python's caches are left in it (checked now, after its sub-folders)
            for root, _, _ in os.walk(f, topdown=False):
                left = [x for x in os.listdir(root) if x != "__pycache__" and not x.endswith(".pyc")]
                if not left:
                    shutil.rmtree(root, ignore_errors=True)
            if os.path.isdir(f):
                say("%s has files that aren't ours, leaving it" % os.path.relpath(f, KLIPPER), err=True)
    if n:
        say("unlinked %d file%s" % (n, "" if n == 1 else "s"))
        changed = True
    for h, _ in sections(a["moonraker"]):
        drop_section(h)
    if os.path.isdir(d):
        shutil.rmtree(d)
        say("deleted " + d)
        changed = True


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd not in ("install", "status", "remove"):
        print("usage: ravenos-addon.py install|status|remove < addon.json", file=sys.stderr)
        sys.exit(2)
    a = load()
    if cmd == "status":
        print(status(a))
        return
    if cmd == "remove":
        remove(a)
        say("%s %s" % (a["name"], "removed" if changed else "not installed"))
        return
    fresh = not os.path.isdir(clone_dir(a))
    try:
        install(a)
    except SystemExit:
        # A clone made by this run goes again when the install stops (printer Pis stay clean); links to it go too.
        if fresh and os.path.isdir(clone_dir(a)):
            remove(a)
        raise
    say("%s %s" % (a["name"], "installed" if changed else "already installed"))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
"""RavenOS camera watchdog: runs on the printer's Pi as the printer user (no sudo), service ravenos-watchdog.

Crowsnest often fails to start ustreamer at boot (the camera isn't ready yet). During the first minutes after boot this
restarts crowsnest through Moonraker until every camera in crowsnest.conf answers a snapshot, then it's done until the
next boot. (It replaces the old r3dtech-watchdog from the older setup; its boot crash is gone with it, and a
board Klipper refuses is handled by Moonraker's ravenos part + the Flash boards page, Q101.)

Log: ~/printer_data/logs/ravenos-watchdog.log (visible in Mainsail). Python 3.7+, stdlib only.
"""
import json
import os
import re
import time
import urllib.request

HOME = os.path.expanduser("~")
DATA = os.path.join(HOME, "printer_data")
LOG = os.path.join(DATA, "logs", "ravenos-watchdog.log")
CROWSNEST_CONF = os.path.join(DATA, "config", "crowsnest.conf")
MOONRAKER = "http://127.0.0.1:7125"

POLL = 5                # seconds
CAM_BOOT_WINDOW = 420   # only this long after boot
CAM_FIRST_CHECK = 45    # uptime before the first check
CAM_RETRY = 25          # seconds between crowsnest restarts


def log(msg):
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 1_000_000:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def http(path, method="GET", timeout=5):
    req = urllib.request.Request(MOONRAKER + path, method=method, data=b"" if method == "POST" else None)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def uptime():
    with open("/proc/uptime") as f:
        return float(f.read().split()[0])


def crowsnest_active():
    """True/False, or None while Moonraker can't be asked yet."""
    try:
        st = http("/machine/system_info")["result"]["system_info"]["service_state"]
    except Exception:
        return None
    return st.get("crowsnest", {}).get("active_state") == "active"


def cam_ports(conf_text):
    """The port of every [cam …] section in crowsnest.conf."""
    ports = []
    for section in re.split(r"^\[", conf_text, flags=re.M):
        if section.startswith("cam"):
            m = re.search(r"^\s*port\s*:\s*(\d+)", section, flags=re.M)
            if m:
                ports.append(int(m.group(1)))
    return ports


def cam_ok(port):
    for path in ("/?action=snapshot", "/snapshot"):   # ustreamer / camera-streamer
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=4) as r:
                if r.status == 200 and len(r.read(2048)) > 100:
                    return True
        except Exception:
            pass
    return False


def main():
    log("watchdog started (uptime %ds)" % uptime())
    nxt = 0.0
    while uptime() < CAM_BOOT_WINDOW + CAM_RETRY:
        now = time.time()
        if uptime() >= CAM_FIRST_CHECK and now >= nxt:
            try:
                with open(CROWSNEST_CONF) as f:
                    ports = cam_ports(f.read())
            except OSError:
                ports = []
            active = crowsnest_active()
            if not ports or active is False:
                log("no crowsnest camera configured/active: camera check skipped")
                break
            if active is None:
                nxt = now + POLL
            else:
                bad = [p for p in ports if not cam_ok(p)]
                if not bad:
                    log("camera OK on port(s) %s" % ports)
                    break
                if uptime() > CAM_BOOT_WINDOW:
                    log("GAVE UP on camera: no stream on port(s) %s" % bad)
                    break
                log("no camera stream on port(s) %s: restarting crowsnest" % bad)
                try:
                    http("/machine/services/restart?service=crowsnest", "POST", 15)
                except Exception as e:
                    log("  crowsnest restart failed: %s" % e)
                nxt = now + CAM_RETRY
        time.sleep(POLL)
    # done for this boot: stay alive quietly, so systemd doesn't start it again
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()

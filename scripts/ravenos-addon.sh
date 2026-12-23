#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Add-ons the printer's hardware needs, installed by the app after step 9 saves (design t9 §2a, Q145 = 2).
# Each step checks first, so running it again changes nothing.
#
#   ravenos-addon.sh install <name>   clone, Python packages, link into Klipper, Moonraker update entry
#   ravenos-addon.sh status  <name>   prints "installed" or "missing"
#   ravenos-addon.sh remove  <name>   unlink from Klipper, drop the exclude lines and the Moonraker entry, delete the clone
#
# Last line of `install`: "ravenos-addon: <name> installed" (something changed, Klipper must restart) or
# "ravenos-addon: <name> already installed". Last line of `remove`: "ravenos-addon: <name> removed" (Klipper must
# restart) or "ravenos-addon: <name> not installed". Exit 3 = unknown add-on.
#
# Add-ons:
#   beacon   Beacon probe plugin (beacon3d/beacon_klipper, GPL-3.0). Its firmware is not flashed here: Beacon's own
#            install.sh does that when Moonraker updates it. (install / status only)
#   Every other add-on (drivers', MMU/MCU units') comes from our library and is installed by ravenos-addon.py, which
#   the app feeds the library entry (design-hardware-profiler §3.6a). No part is known by name here.
#
# Runs as the printer user (no root). Links go into klippy/extras and are hidden from Klipper's git (.git/info/exclude).
# The Moonraker entry shows after Moonraker's next start (the app's next step reboots the Pi).
set -euo pipefail
cmd="${1:-}"
name="${2:-}"
klipper="$HOME/klipper"
kenv="$HOME/klippy-env"
extras="$klipper/klippy/extras"
exclude="$klipper/.git/info/exclude"
conf="$HOME/printer_data/config/moonraker.conf"
say() { echo "ravenos-addon: $*"; }
changed=0

link_module() { # <file in the repo>
    local f="$1" n
    n="$(basename "$f")"
    if [ -e "$extras/$n" ] && [ ! -L "$extras/$n" ]; then
        say "Klipper has its own extras/$n, not replacing it" >&2
        return 1
    fi
    if [ "$(readlink "$extras/$n" 2>/dev/null || true)" != "$f" ]; then
        ln -sfn "$f" "$extras/$n"
        say "linked $n into Klipper"
        changed=1
    fi
    if [ -d "$klipper/.git" ]; then
        grep -qxF "klippy/extras/$n" "$exclude" 2>/dev/null || echo "klippy/extras/$n" >> "$exclude"
    fi
}

# ---- beacon ----
beacon_dir() { # an existing clone, else Beacon's docs' place
    local d
    for d in "$HOME/beacon_klipper" "$HOME/beacon"; do
        [ -f "$d/beacon.py" ] && { echo "$d"; return; }
    done
    echo "$HOME/beacon_klipper"
}
beacon_status() {
    local d
    d="$(beacon_dir)"
    [ -f "$d/beacon.py" ] && [ "$(readlink "$extras/beacon.py" 2>/dev/null || true)" = "$d/beacon.py" ] && echo installed || echo missing
}
beacon_install() {
    local d
    d="$(beacon_dir)"
    if [ ! -f "$d/beacon.py" ]; then
        say "downloading the Beacon plugin"
        git clone -q https://github.com/beacon3d/beacon_klipper.git "$d"
        changed=1
    fi
    if ! "$kenv/bin/python" -c 'import numpy, scipy' 2>/dev/null; then
        say "installing Python packages (numpy, scipy), this can take a while"
        "$kenv/bin/pip" install -q -r "$d/requirements.txt"
        changed=1
    fi
    link_module "$d/beacon.py"
    if [ -f "$conf" ] && ! grep -q '^\[update_manager beacon\]' "$conf"; then
        printf '\n[update_manager beacon]\ntype: git_repo\nchannel: dev\npath: %s\norigin: https://github.com/beacon3d/beacon_klipper.git\nvirtualenv: %s\nrequirements: requirements.txt\ninstall_script: install.sh\nis_system_service: False\nmanaged_services: klipper\ninfo_tags:\n  desc=Beacon Surface Scanner\n' \
            "${d/#$HOME/\~}" "${kenv/#$HOME/\~}" >> "$conf"
        say "added to Moonraker's update list"
    fi
}

case "$cmd:$name" in
install:beacon | status:beacon) ;;
remove:beacon) say "removing beacon isn't supported yet" >&2; exit 3 ;;
install:* | status:* | remove:*) say "unknown add-on '$name'" >&2; exit 3 ;;
*) echo "usage: ravenos-addon.sh install|status|remove <name>" >&2; exit 2 ;;
esac
[ -d "$extras" ] && [ -x "$kenv/bin/python" ] || { say "no Klipper at $klipper (or no $kenv)" >&2; exit 1; }

if [ "$cmd" = status ]; then
    "${name}_status"
    exit 0
fi
if [ "$cmd" = remove ]; then
    "${name}_remove"
    if [ "$changed" = 1 ]; then say "$name removed"; else say "$name not installed"; fi
    exit 0
fi
"${name}_install"
if [ "$changed" = 1 ]; then say "$name installed"; else say "$name already installed"; fi

#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Links the third-party Klipper modules this printer has, each from its own GitHub repo in the home folder (GPL-3.0,
# credited in THIRD-PARTY.md):
#   klipper_tmc_autotune  andrewmcgr  [autotune_tmc <stepper>] + motor database
#   tmc-4671              andrewmcgr  [tmc4671 <stepper>], beta
# Nothing is installed here (Q593): the app's save installs a module with ravenos-addon.py while a motor uses it, and
# removes it when none does.
#
#   klipper-plugins.sh link [klipper folder]   link-klipper-modules.sh runs this before every Klipper start
#
# Runs as the printer user. Links go into klippy/extras and are hidden from Klipper's git (.git/info/exclude).
set -euo pipefail
cmd="${1:-}"
klipper="${2:-$HOME/klipper}"
[ -d "$klipper/klippy/extras" ] || { echo "klipper-plugins: no Klipper at $klipper" >&2; exit 1; }
extras="$klipper/klippy/extras"
exclude="$klipper/.git/info/exclude"

PLUGINS="klipper_tmc_autotune tmc-4671"

link_repo() { # <repo dir>
    local repo="$1" f name l
    # links into this repo whose file is gone upstream
    for l in "$extras"/*; do
        [ -L "$l" ] || continue
        case "$(readlink "$l")" in "$repo"/*) [ -e "$l" ] || rm -f "$l" ;; esac
    done
    # the module files: top-level .py (not the package's __init__.py) and .cfg (autotune's motor database)
    for f in "$repo"/*.py "$repo"/*.cfg; do
        [ -e "$f" ] || continue
        name="$(basename "$f")"
        case "$name" in __init__.py|setup.py|conftest.py) continue ;; esac
        if [ -e "$extras/$name" ] && [ ! -L "$extras/$name" ]; then
            echo "klipper-plugins: Klipper has its own extras/$name, not replacing it" >&2
            continue
        fi
        ln -sfn "$f" "$extras/$name"
        if [ -d "$klipper/.git" ]; then
            grep -qxF "klippy/extras/$name" "$exclude" 2>/dev/null || echo "klippy/extras/$name" >> "$exclude"
        fi
    done
    echo "klipper-plugins: $(basename "$repo") linked"
}

[ "$cmd" = link ] || { echo "usage: klipper-plugins.sh link [klipper folder]" >&2; exit 2; }
for name in $PLUGINS; do
    # if, not &&: a missing module at the end of the list would make the whole script fail
    if [ -d "$HOME/$name" ]; then link_repo "$HOME/$name"; fi
done

#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Links RavenOS's own Klipper modules (klippy/kinematics/*.py, klippy/extras/*.py in this folder) into Klipper,
# so they update with this folder. The links are hidden from Klipper's git (.git/info/exclude), so Mainsail's
# update page doesn't call Klipper "dirty". Safe to run again; stale links to removed RavenOS modules go.
#
#   link-klipper-modules.sh [klipper folder]   (default ~/klipper)
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
klipper="${1:-$HOME/klipper}"
[ -d "$klipper/klippy" ] || { echo "link-klipper-modules: no Klipper at $klipper" >&2; exit 1; }
exclude="$klipper/.git/info/exclude"

for kind in kinematics extras; do
    dst="$klipper/klippy/$kind"
    # stale links into our folder (module removed or renamed)
    for l in "$dst"/*.py; do
        [ -L "$l" ] || continue
        case "$(readlink "$l")" in "$here"/*) [ -e "$l" ] || rm -f "$l" ;; esac
    done
    for f in "$here/klippy/$kind"/*.py; do
        [ -e "$f" ] || continue
        name="$(basename "$f")"
        if [ -e "$dst/$name" ] && [ ! -L "$dst/$name" ]; then
            echo "link-klipper-modules: Klipper has its own $kind/$name, not replacing it" >&2
            exit 1
        fi
        ln -sfn "$f" "$dst/$name"
        if [ -d "$klipper/.git" ]; then
            grep -qxF "klippy/$kind/$name" "$exclude" 2>/dev/null || echo "klippy/$kind/$name" >> "$exclude"
        fi
        echo "link-klipper-modules: $kind/$name"
    done
done
# ...and the third-party modules this printer has (TMC Autotune, TMC-4671); a problem there never stops ours
bash "$here/scripts/klipper-plugins.sh" link "$klipper" || echo "link-klipper-modules: third-party modules not linked" >&2

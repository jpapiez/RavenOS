#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Klipper's post-merge hook (linked as ~/klipper/.git/hooks/post-merge by the installer). Runs after every Klipper
# update, before Klipper restarts, while the old Klipper still talks to the boards. It only checks: when the update
# needs the boards flashed, the "Your boards need flashing" notification appears (Mainsail bell, RavenOS page, app) and
# nothing is flashed until Start is pressed (Q101). Never fails the update.
SCRIPT_DIR="$(cd -- "$(dirname -- "$(realpath -- "${BASH_SOURCE[0]}")")" && pwd)"
KLIPPER_DIR="$(git rev-parse --show-toplevel 2> /dev/null || echo "$HOME/klipper")"
echo "##### RavenOS: do the boards need flashing for this Klipper?"
python3 -I "$SCRIPT_DIR/ravenos-flash-update.py" check --mark --klipper "$KLIPPER_DIR" || true
exit 0

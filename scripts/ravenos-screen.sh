#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Screen rotation for KlipperScreen (Q297 = 3, docs/design-screen-rotation.md in RavenOS-Configurator), as root.
# Used by a new install (choices.json "screenRotation") and by the RavenOS System page (Moonraker's
# POST /server/ravenos/screen, through the sudoers line ravenos-system.sh writes).
#
#   ravenos-screen status          → {"screen": true|false, "rotation": 0|90|180|270}
#   ravenos-screen rotate <deg>    deg = 0, 90, 180 or 270, clockwise; 0 removes our files
#
# KlipperScreen runs on X11, so the picture turns with an X "Monitor" section and the touch input with libinput's
# calibration matrix (udev). The Monitor section is written for every output a Pi can have, so the screen turns
# whichever port it's on; all sections are the same, so it doesn't matter which one X picks. The touch rule applies
# to any touchscreen (Q316 = 2). The "left" pair (X left + 0 -1 1 1 0 0 0 0 1) was proven on a BTT HDMI7.
#
# RAVENOS_SCREEN_ROOT (tests): a folder that stands in for /; nothing is restarted then.
set -euo pipefail

root="${RAVENOS_SCREEN_ROOT:-}"
xconf="$root/etc/X11/xorg.conf.d/90-ravenos-rotate.conf"
urule="$root/etc/udev/rules.d/99-ravenos-touch.rules"
unit="$root/etc/systemd/system/KlipperScreen.service"
OUTPUTS="HDMI-1 HDMI-2 HDMI-A-1 HDMI-A-2 DSI-1 DSI-2"

die() { echo "ravenos-screen: $*" >&2; exit 1; }

xname() { # degrees clockwise → X Rotate value
	case "$1" in 90) echo right ;; 180) echo inverted ;; 270) echo left ;; *) echo normal ;; esac
}
matrix() { # degrees clockwise → libinput calibration matrix (touch turns with the picture)
	case "$1" in
	90) echo "0 1 0 -1 0 1 0 0 1" ;;
	180) echo "-1 0 1 0 -1 1 0 0 1" ;;
	270) echo "0 -1 1 1 0 0 0 0 1" ;;
	*) echo "1 0 0 0 1 0 0 0 1" ;;
	esac
}

current() {
	local r
	r=$(sed -n 's/^[[:space:]]*Option "Rotate" "\([a-z]*\)".*/\1/p' "$xconf" 2> /dev/null | head -n1)
	case "$r" in right) echo 90 ;; inverted) echo 180 ;; left) echo 270 ;; *) echo 0 ;; esac
}

installed() { [ -e "$unit" ] || { [ -z "$root" ] && systemctl cat KlipperScreen > /dev/null 2>&1; }; }

apply() {
	[ -n "$root" ] && return 0
	udevadm control --reload || true
	udevadm trigger --action=change --subsystem-match=input || true
	udevadm settle || true
	# X reads the Monitor section and the touch matrix when it starts; KlipperScreen's service starts X
	systemctl restart KlipperScreen || true
}

case "${1:-}" in
status)
	if installed; then s=true; else s=false; fi
	printf '{"screen": %s, "rotation": %s}\n' "$s" "$(current)"
	;;
rotate)
	deg="${2:-}"
	case "$deg" in 0 | 90 | 180 | 270) ;; *) die "rotation must be 0, 90, 180 or 270, not '$deg'" ;; esac
	[ -n "$root" ] || [ "$(id -u)" = 0 ] || die "needs root: sudo $0 rotate $deg"
	installed || die "no touch screen installed (KlipperScreen)"
	if [ "$deg" = 0 ]; then
		rm -f "$xconf" "$urule"
	else
		mkdir -p "$(dirname "$xconf")" "$(dirname "$urule")"
		{
			echo "# RavenOS screen rotation: ${deg}° clockwise (written by ravenos-screen, change it on the RavenOS System page)"
			for o in $OUTPUTS; do
				printf 'Section "Monitor"\n\tIdentifier "%s"\n\tOption "Rotate" "%s"\nEndSection\n' "$o" "$(xname "$deg")"
			done
		} > "$xconf.new"
		mv "$xconf.new" "$xconf"
		# after 60-input-id.rules, which sets ID_INPUT_TOUCHSCREEN
		{
			echo "# RavenOS screen rotation: the touch input turns with the picture (${deg}° clockwise), any touchscreen"
			echo "ACTION==\"add|change\", SUBSYSTEM==\"input\", KERNEL==\"event*\", ENV{ID_INPUT_TOUCHSCREEN}==\"1\", ENV{LIBINPUT_CALIBRATION_MATRIX}=\"$(matrix "$deg")\""
		} > "$urule.new"
		mv "$urule.new" "$urule"
	fi
	apply
	echo "screen rotation: ${deg}°"
	;;
*)
	die "usage: $0 status | rotate 0|90|180|270"
	;;
esac

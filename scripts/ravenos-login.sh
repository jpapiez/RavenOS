#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# The RavenOS logo and a few info lines when someone logs in to the Pi (Q216). Started by
# /etc/profile.d/ravenos-login.sh (from ravenos-system.sh), as the printer user and only in a terminal: the app's own
# SSH commands never run it. It only reads, and waits at most 2 seconds for Moonraker.
# The logo is assets/ravenos-logo-white.svg in braille dots, 78 wide; "aven" has the terminal's own text colour,
# so it also reads on a light background.

ravenos=$(cd "$(dirname "$0")/.." && pwd)

# #72b41a, after the nearest of the 256 colours for terminals that don't know exact colours
g=$(printf '\033[38;5;70m\033[38;2;114;180;26m')
n=$(printf '\033[0m')

cols=$(stty size 2> /dev/null | cut -d' ' -f2)
echo
# the Pi's own screen (TERM=linux) doesn't have the dot characters
if [ "${cols:-80}" -ge 78 ] && [ "$TERM" != linux ]; then
	printf '%s\n' "${g}⠻⢿⣿⣿⣿⣿⣿⣿⣶⣤⡀ ${n}                                           ${g} ⢀⣤⣶⣿⣿⣿⣿⣷⣦⡀   ⢠⣶⣿⣿⣿⣿⣿⣷ ${n}"
	printf '%s\n' "${g}      ⠙⢿⣿⣿⣧ ${n} ⢠⣤⣤⣤⣤⣤⣄   ⣤⣤⡄   ⢠⣤⣤⠄  ⣠⣤⣤⣤⣤⣄   ⢠⣤⣤⡄⣠⣤⣤⣤⡀  ${g}⢠⣿⣿⡿⠋  ⠉⢻⣿⣿⣆  ⣿⣿⣟⠁  ⠈⠉ ${n}"
	printf '%s\n' "${g}  ⣠⣴⣶⣿⣿⣶⣿⣿⡟ ${n} ⠘⠛⠉⠉⠙⢿⣿⣷  ⢹⣿⣿⡀ ⢀⣾⣿⡟ ⢠⣾⣿⡟⠋⠙⢻⣿⣷⡀ ⢸⣿⣿⣿⠛⠛⢿⣿⣿  ${g}⢸⣿⣿⡇     ⣿⣿⣿  ⠻⣿⣿⣷⣶⣦⣤⣀ ${n}"
	printf '%s\n' "${g}⢀⣾⣿⣿⣿⣿⣿⣿⠿⠋  ${n} ⣴⣶⣿⣿⣿⣿⣿⣿   ⢻⣿⣷ ⣼⣿⡿  ⢸⣿⣿⣷⣶⣶⣾⣿⣿⡇ ⢸⣿⣿⡇  ⢸⣿⣿⡇ ${g}⢸⣿⣿⡇    ⢀⣿⣿⣿   ⠈⠙⠛⠛⠿⣿⣿⣧${n}"
	printf '%s\n' "${g}⣾⣿⡇  ⠙⢿⣿⣷⣄  ${n}⢸⣿⣿⡇ ⢀⣼⣿⣿   ⠈⢿⣿⣷⣿⣿⠁  ⠸⣿⣿⣇   ⢀⣀  ⢸⣿⣿⡇  ⢸⣿⣿⡇ ${g}⠈⢿⣿⣿⣄⣀⢀⣀⣼⣿⣿⠇  ⣦⣄⣀⡀⢀⣀⣿⣿⡿${n}"
	printf '%s\n' "${g}⠿⠿⠇    ⠙⠿⠿⠷ ${n}⠈⠻⢿⣿⣿⠟⠹⠿⠿    ⠘⠿⠿⠿⠃    ⠙⠻⢿⣿⣿⣿⠿⠿  ⠸⠿⠿⠇  ⠸⠿⠿⠇ ${g}  ⠙⠿⢿⣿⣿⣿⠿⠟⠁   ⠻⠿⢿⣿⣿⣿⡿⠟⠁${n}"
else
	printf '%s\n' "${g}R${n}aven${g}OS${n}"
fi
echo

line() { printf '  %s%-9s%s %s\n' "$g" "$1" "$n" "$2"; }

# version numbers, never commit numbers (Q386/Q387); same rules as RavenOS-Configurator core ravenos-version.ts:
# v0.1.0 = release · v0.1.0-dev(.N) = work towards it · v0.1.0+N = changes after a release · no tag = internal build
version_label() {
	local d=${1%-dirty} tag n
	case "$d" in
		'') echo "not found" ;;
		*-[0-9]*-g[0-9a-f]*)
			n=${d%-g*}; tag=${n%-*}; n=${n##*-}
			if [ "$n" = 0 ]; then echo "$tag"; elif [ "${tag%-dev}" != "$tag" ]; then echo "$tag.$n"; else echo "$tag+$n"; fi ;;
		*[!0-9a-f]*) echo "$d" ;;
		*) echo "internal build" ;;
	esac
}
version() { version_label "$(git -C "$1" describe --tags --always 2> /dev/null)"; }

klipper_state() {
	info=$(curl -s -m 2 http://127.0.0.1:7125/printer/info 2> /dev/null)
	case "$info" in
		*'"state":"ready"'* | *'"state": "ready"'*) echo "running" ;;
		*'"state":"startup"'* | *'"state": "startup"'*) echo "starting" ;;
		*'"state":"shutdown"'* | *'"state": "shutdown"'*) echo "stopped (shutdown), see the web page" ;;
		*'"state":"error"'* | *'"state": "error"'*) echo "stopped with an error, see the web page" ;;
		'') echo "unknown, Moonraker doesn't answer" ;;
		*) echo "not running" ;;
	esac
}

ips=$(hostname -I 2> /dev/null | tr ' ' '\n' | grep -F . | paste -sd' ')
line Printer "$(hostname)"
line Address "${ips:-no network}"
line RavenOS "$(version "$ravenos")"
line Klipper "$(git -C "$HOME/klipper" describe --tags --always 2> /dev/null || echo "not found"), $(klipper_state)"
echo

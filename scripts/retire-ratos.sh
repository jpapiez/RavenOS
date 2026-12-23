#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS T9: retire what RatOS left behind on a printer that now runs RavenOS. Back up first (on the PC).
#
#   retire-ratos.sh config     the config folder: RatOS (link into the old configurator), RatOS.cfg, ratos_generated/,
#                              ratos-variables.cfg. Refuses while printer.cfg or any RavenOS file still includes them.
#   sudo retire-ratos.sh system   the rest (Q131): the old configurator (~/ratos-configurator, its service, nginx
#                              /configure, the `ratos` command, sudoers, git hooks, Klipper add-on links into it,
#                              ~/printer_data/ratos), RatOS's udev rules (/dev/RatOS/…). The VAOC camera becomes
#                              /dev/RavenOS/vaoc-camera (crowsnest.conf follows) and the boot camera watchdog moves to
#                              RavenOS (ravenos-watchdog). Back up first: the configurator repo may hold unpushed commits.
#
# "config" runs as the printer user (pi); "system" needs root (sudo). Both print what they remove.
set -euo pipefail

CONFIG_DIR="${CONFIG_DIR:-$HOME/printer_data/config}"
die() { echo "retire-ratos: $*" >&2; exit 1; }

retire_config() {
	cd "$CONFIG_DIR" || die "no config folder $CONFIG_DIR"
	[ -f RavenOS.cfg ] || die "RavenOS.cfg missing: this printer doesn't run RavenOS yet"
	# nothing that Klipper reads may still point at the RatOS files
	local users
	users=$(grep -rlE '^\s*\[include\s+(RatOS\.cfg|RatOS/|ratos_generated/|ratos-variables)' \
		--include='*.cfg' printer.cfg RavenOS.cfg RavenOS 2>/dev/null || true)
	[ -z "$users" ] || die "still included from: $users"
	grep -qE '^\s*filename:.*ratos-variables\.cfg' RavenOS.cfg RavenOS/*.cfg 2>/dev/null && die "[save_variables] still uses ratos-variables.cfg"
	local item
	for item in RatOS RatOS.cfg ratos_generated ratos-variables.cfg; do
		if [ -L "$item" ] || [ -e "$item" ]; then
			rm -rf -- "$item"
			echo "removed $CONFIG_DIR/$item"
		fi
	done
}

retire_system() {
	[ "$(id -u)" = 0 ] || die "system needs root: sudo $0 system"
	local user="${SUDO_USER:-pi}" home f t
	home=$(getent passwd "$user" | cut -d: -f6)
	local ravenos="$home/printer_data/config/RavenOS"
	[ -d "$ravenos" ] || die "no RavenOS folder in $home/printer_data/config"
	rm_() { if [ -L "$1" ] || [ -e "$1" ]; then rm -rf -- "$1"; echo "removed $1"; fi; }

	# the old camera watchdog (it ran from the RatOS folder) and the fork's service; RavenOS's watchdog: ravenos-system.sh below
	for t in r3dtech-watchdog ratos-configurator; do
		if [ -e "/etc/systemd/system/$t.service" ]; then
			systemctl disable --now "$t" 2> /dev/null || true
			rm_ "/etc/systemd/system/$t.service"
		fi
	done
	systemctl daemon-reload
	[ ! -f "$home/printer_data/moonraker.asvc" ] || sed -i '/^ratos-configurator$/d;/^r3dtech-watchdog$/d' "$home/printer_data/moonraker.asvc"

	# nginx: the /configure location and its upstream (checked with nginx -t, put back if it fails)
	for f in /etc/nginx/sites-available/*; do
		grep -q 'upstream configurator' "$f" || continue
		cp -a "$f" "/tmp/retire-ratos.nginx.bak"
		python3 - "$f" <<'PY'
import re, sys
p = sys.argv[1]
s = open(p).read()
s = re.sub(r"^\s*upstream configurator \{[^}]*\}\n", "", s, flags=re.M)
s = re.sub(r"^(\s*)location /configure \{.*?^\1\}\n", "", s, flags=re.M | re.S)
open(p, "w").write(s)
PY
		if nginx -t 2> /dev/null; then
			systemctl reload nginx
			echo "nginx: /configure removed from $f"
			rm -f /tmp/retire-ratos.nginx.bak
		else
			cp -a /tmp/retire-ratos.nginx.bak "$f"
			rm -f /tmp/retire-ratos.nginx.bak
			die "nginx didn't accept the change, $f put back"
		fi
	done

	# Klipper add-on links, git hooks and the command that point into the old configurator
	find "$home/klipper/klippy" -lname '*ratos-configurator*' -print -delete
	for f in "$home"/*/.git/hooks/*; do
		if [ -L "$f" ] && readlink "$f" | grep -q 'ratos'; then rm_ "$f"
		elif [ -f "$f" ] && grep -q 'ratos-common.sh' "$f"; then rm_ "$f"; fi
	done
	rm_ /usr/local/bin/ratos
	for f in /etc/sudoers.d/*ratos*; do [ -e "$f" ] && rm_ "$f" || true; done

	# udev: RatOS's names (/dev/RatOS/…) and board rules (they run a RatOS script); the VAOC camera gets a RavenOS name
	rm_ /etc/udev/rules.d/97-vaoc.rules
	rm_ /etc/udev/rules.d/97-ratos.rules
	for f in /etc/udev/rules.d/98-*.rules; do
		if [ -L "$f" ] && readlink "$f" | grep -q 'RatOS'; then rm_ "$f"
		elif [ -f "$f" ] && grep -q 'config/RatOS/' "$f"; then rm_ "$f"; fi
	done
	udevadm control --reload
	# RavenOS's own: VAOC camera name, camera watchdog, ModemManager off (same as a new install)
	bash "$ravenos/scripts/ravenos-system.sh" "$user"
	local cn="$home/printer_data/config/crowsnest.conf"
	if [ -f "$cn" ] && grep -q '/dev/RatOS/rr-vaoc-camera' "$cn"; then
		sed -i 's#/dev/RatOS/rr-vaoc-camera#/dev/RavenOS/vaoc-camera#' "$cn"
		echo "crowsnest.conf: VAOC camera is /dev/RavenOS/vaoc-camera"
		systemctl restart crowsnest || true
	fi

	# the old configurator itself, and its settings folder
	rm_ "$home/ratos-configurator"
	rm_ "$home/printer_data/ratos"
	rm_ "$home/.ratos.env.system"
}

case "${1:-}" in
	config) retire_config ;;
	system) retire_system ;;
	*) die "usage: retire-ratos.sh config | sudo retire-ratos.sh system" ;;
esac

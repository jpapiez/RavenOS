#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# New system parts after a RavenOS update (design-ab-upgrades.md §10b, Q382 = 2, Q385 = 2). The parts ravenos-system.sh
# installs as root (services, sudoers lines, the apt hook, the A/B scripts, the screen tool) only change when someone
# runs it; a RavenOS update from Mainsail doesn't. The RavenOS System page shows "Install" when the folder's parts
# differ from the installed ones; this runs ravenos-system.sh again.
# Q385 = 2: it installs from the RavenOS folder. The check against RavenOS on GitHub comes when the repo is public.
#
#   ravenos-parts.sh sum <scripts dir>   the parts' checksum (no root needed; ravenos-system.sh notes it after installing)
#   ravenos-parts.sh status              one line of JSON for Moonraker
#   ravenos-parts.sh install             run ravenos-system.sh again, in its own unit (only while idle)
#
# Installed root-owned as /usr/local/lib/ravenos/ravenos-parts.sh (link /usr/local/sbin/ravenos-parts); the RavenOS
# folder and the printer user are noted next to it by ravenos-system.sh.
set -Eeuo pipefail
export LC_ALL=C
PATH=/usr/sbin:/usr/bin:/sbin:/bin

# what ravenos-system.sh installs as root out of the folder; the rest runs from the folder and updates with it
RAVENOS_PARTS="ravenos-system.sh ravenos-parts.sh ravenos-ab.sh ravenos-ab-check.sh ravenos-ab-watchdog.sh ravenos-ab-policy.sh ravenos-screen.sh"
L=/usr/local/lib/ravenos
V=/var/lib/ravenos # result + log of the last install

die() { echo "ravenos-parts: $*" >&2; exit 1; }
# Q533: whole-line comments and blank lines don't count (a "#" after code does: in shell it may be text in quotes).
# The Configurator uses this same sum to decide whether a RavenOS update needs the password.
code_only() { grep -v -e '^[[:space:]]*#' -e '^[[:space:]]*$' "$1" || true; }
parts_sum() {
	local f
	for f in $RAVENOS_PARTS; do
		if [ -f "$1/$f" ]; then printf '%s %s\n' "$f" "$(code_only "$1/$f" | sha1sum | cut -c1-40)"; else printf '%s -\n' "$f"; fi
	done | sha1sum | cut -c1-16
}

[ "${1:-}" != sum ] || { [ -d "${2:-}" ] || die "usage: ravenos-parts.sh sum <scripts dir>"; parts_sum "$2"; exit 0; }
[ "$(id -u)" = 0 ] || die "needs root"
folder=$(cat "$L/folder" 2> /dev/null || true)
user=$(cat "$L/user" 2> /dev/null || true)
[ -n "$folder" ] && [ -n "$user" ] || die "the system parts were installed by an older RavenOS. Run ravenos-system.sh once"

printing() {
	local st
	st=$(curl -fsS -m 5 'localhost:7125/printer/objects/query?print_stats' 2> /dev/null | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["result"]["status"]["print_stats"]["state"])' 2> /dev/null || true)
	[ "$st" = printing ] || [ "$st" = paused ]
}
installing() { systemctl is-active -q ravenos-parts-install 2> /dev/null; }
# why Install can't run now (empty = it can)
blocked() {
	if installing; then echo "The system parts are being installed."; return; fi
	if systemctl is-active -q r3dtech-install 2> /dev/null; then echo "Wait until the first-start install has finished."; return; fi
	if printing; then echo "Not while the printer prints."; return; fi
	if [ -x /usr/local/sbin/ravenos-ab ]; then
		local ab
		ab=$(/usr/local/sbin/ravenos-ab status 2> /dev/null | tail -n 1 || true)
		case "$ab" in
			*'"onTrial": true'*) echo "Wait until the system's start checks are done."; return ;;
			*'"preparing": true'*) echo "Wait until the safety copy is done."; return ;;
		esac
	fi
}
version() { # the folder's version as Mainsail shows it, read as the printer user (git refuses root in a user's folder)
	local h
	h=$(getent passwd "$user" | cut -d: -f6)
	HOME=$h setpriv --reuid="$user" --regid="$(id -g "$user")" --init-groups git -C "$folder" describe --tags --always 2> /dev/null || true
}

case "${1:-}" in
status)
	have=$(parts_sum "$folder/scripts")
	was=$(cat "$L/parts-sum" 2> /dev/null || true)
	HAVE=$have WAS=$was VER=$(version) BUSY=$(installing && echo 1 || true) BLOCKED=$(blocked) \
		RESULT=$(cat "$V/parts-result" 2> /dev/null || true) WHEN=$(stat -c %Y "$V/parts-result" 2> /dev/null || true) \
		LAST=$(grep -v '^\s*$' "$V/parts.log" 2> /dev/null | tail -n 1 || true) \
		RESTART=$(grep -qi 'next restart' "$V/parts.log" 2> /dev/null && echo 1 || true) BOOT=$(awk '/^btime/ { print $2 }' /proc/stat) python3 -I -c 'import json,os
e=os.environ
print(json.dumps({"parts":True,"pending":e["HAVE"]!=e["WAS"],"version":e["VER"],"installing":e["BUSY"]=="1",
  "blocked":e["BLOCKED"],"result":e["RESULT"],"when":int(e["WHEN"]) if e["WHEN"].isdigit() else None,
  "message":e["LAST"],"restartNeeded":e["RESTART"]=="1","bootedAt":int(e["BOOT"])}))'
	;;
install)
	if [ -z "${RAVENOS_PARTS_DETACHED:-}" ]; then
		why=$(blocked)
		[ -z "$why" ] || die "${why%.}"
		[ -f "$folder/scripts/ravenos-system.sh" ] || die "no ravenos-system.sh in the RavenOS folder"
		bash -n "$folder/scripts/ravenos-system.sh" 2> /dev/null || die "ravenos-system.sh in the RavenOS folder is broken. Update RavenOS again"
		mkdir -p "$V"
		rm -f "$V/parts-result"
		# its own unit: goes on when Moonraker restarts or the page is closed
		systemd-run -q --collect --unit=ravenos-parts-install -E RAVENOS_PARTS_DETACHED=1 /usr/local/sbin/ravenos-parts install ||
			die "couldn't start it (is it already running?)"
		exit 0
	fi
	rc=0
	nice -n 10 bash "$folder/scripts/ravenos-system.sh" "$user" > "$V/parts.log" 2>&1 || rc=$?
	if [ "$rc" = 0 ]; then echo ok > "$V/parts-result"; else echo failed > "$V/parts-result"; fi
	exit "$rc"
	;;
*) die "usage: ravenos-parts.sh sum <dir> | status | install" ;;
esac

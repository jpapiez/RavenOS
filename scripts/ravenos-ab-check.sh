#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# A/B safety: runs at every start (ravenos-ab-check.service). On a trial start it checks the system for up to 5
# minutes: all good = this side becomes the normal one, otherwise the Pi restarts, which lands on the other system.
# Trial kinds (the "trial" note, "<kind> <side>"): update = the running side after a kernel/boot-file update, with the
# safety copy as fallback (design §9.10); back = going back to the safety copy; upgrade = an upgrade prepared on the
# spare side (§4, unused since Q291 = 2).
# A copy lives in /usr/local/sbin of each system, because the data partition may be what's broken.
set -uo pipefail
export LC_ALL=C
PATH=/usr/sbin:/usr/bin:/sbin:/bin
S=/data/ravenos-ab
LIMIT=300

dt() { local x; x=$(od -An -v -tx1 "/proc/device-tree/chosen/bootloader/$1" 2> /dev/null | tr -d ' \n'); echo $((16#${x:-0})); }
put() { mountpoint -q /data && mkdir -p "$S" && printf '%s\n' "$2" > "$S/$1.new" && mv "$S/$1.new" "$S/$1" && sync "$S"; }
get() { cat "$S/$1" 2> /dev/null; }
# design §10a (Q381): a trial that moved the RavenOS folder (shared data partition) failed: put it back as it was.
# The helpers come from this side's root-owned A/B folder; without it the folder stays and the card says so.
ravenos_back() {
	local v pol=/usr/local/lib/ravenos-ab/ravenos-ab-policy.sh rav=/data/printer_data/config/RavenOS out
	v=$(get trial_ravenos)
	rm -f "$S/trial_ravenos"
	[ -n "$v" ] && [ -d "$rav/.git" ] || return 0
	[ -r "$pol" ] || { put ravenos_error "the A/B helpers are missing, so RavenOS wasn't moved back"; return 0; }
	rm -f "$S/ravenos_kept" "$S/ravenos_error"
	# shellcheck source=ravenos-ab-policy.sh
	if out=$(. "$pol" && ravenos_owner_run "$pol" "$rav" ravenos_folder_move "$rav" "$v" 2> /run/ravenos-ab-check.err); then
		[ -z "$out" ] || put ravenos_kept "$out"
	else
		put ravenos_error "$(tail -n 1 /run/ravenos-ab-check.err)"
	fi
}

root=$(findmnt -no SOURCE /)
num=$(cat "/sys/class/block/$(basename "$root")/partition" 2> /dev/null || echo 0)
case "$num" in 5) side=A boot=2 old=3 ;; 6) side=B boot=3 old=2 ;; *) exit 0 ;; esac

if [ "$(dt tryboot)" != 1 ]; then
	# A normal start. A trial still noted here = the new system never finished its checks.
	for _ in $(seq 1 60); do mountpoint -q /data && break; sleep 1; done
	t=$(get trial)
	if [ -n "$t" ]; then
		if [ "${t##* }" = "$side" ]; then
			rm -f "$S/trial" "$S/trial_ravenos" # it was made the normal side, only the note was left
		else
			if [ "${t%% *}" = update ]; then
				[ -s "$S/reason" ] || put reason "The updated system didn't finish its start checks, or the power was switched off instead of a restart"
				put failed_kind update
			else
				[ -s "$S/reason" ] || put reason "It didn't start, or was restarted before its checks were done"
				rm -f "$S/failed_kind"
			fi
			put result failed
			put spare failed
			ravenos_back
			rm -f "$S/trial"
			echo "back on system $side: $(get reason)"
		fi
	fi
	exit 0
fi

why=
checks() {
	[ "$(dt partition)" = "$boot" ] || { why="It started from the wrong side"; return 1; }
	mountpoint -q /data && touch "$S/.write" 2> /dev/null && rm -f "$S/.write" || { why="The data partition isn't there or can't be written"; return 1; }
	local gw st want
	gw=$(ip route show default 2> /dev/null | awk '{print $3; exit}')
	[ -n "$gw" ] || { why="No network"; return 1; }
	[ "$(get network)" != ping ] || ping -c 1 -W 2 "$gw" > /dev/null 2>&1 || { why="The router doesn't answer"; return 1; }
	curl -fsS -m 5 -o /dev/null localhost:7125/server/info 2> /dev/null || { why="Moonraker doesn't answer"; return 1; }
	curl -fsS -m 5 -o /dev/null localhost/ 2> /dev/null || { why="Mainsail doesn't answer"; return 1; }
	want=$(get klipper)
	st=$(curl -fsS -m 5 localhost:7125/printer/info 2> /dev/null | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["result"]["state"])' 2> /dev/null || echo none)
	[ "$st" = ready ] || [ "$st" = "$want" ] || { why="Klipper says \"$st\", before the upgrade it was \"$want\""; return 1; }
}
keep() { # this side becomes the normal one; the old one stays as the previous system
	local disk m=/run/ravenos-ab-start dev
	disk=/dev/$(lsblk -no PKNAME "$root" | head -1)
	case "$disk" in *[0-9]) dev="${disk}p1" ;; *) dev="${disk}1" ;; esac
	mkdir -p "$m" && mount "$dev" "$m" || return 1
	printf '[all]\ntryboot_a_b=1\nboot_partition=%s\n[tryboot]\nboot_partition=%s\n' "$boot" "$old" > "$m/autoboot.new" &&
		sync "$m/autoboot.new" && mv "$m/autoboot.new" "$m/autoboot.txt" && sync -f "$m/autoboot.txt" && grep -qx "boot_partition=$boot" "$m/autoboot.txt"
	local rc=$?
	umount "$m"
	return $rc
}

echo "system $side is on trial"
good=0
while [ "$(cut -d. -f1 /proc/uptime)" -lt "$LIMIT" ]; do
	# three good rounds in a row, so a service that keeps crashing isn't caught in a good moment
	if checks; then good=$((good + 1)); else good=0; fi
	put checks "$good" # for the app: "checks 2 of 3"
	if [ "$good" -ge 3 ]; then
		if keep; then
			# an update tried on its own side: the other side is still the safety copy; otherwise it's the one that was left
			if [ "$(get trial | cut -d' ' -f1)" = update ]; then put spare copy; else put spare previous; fi
			rm -f "$S/failed_kind"
			put result ok
			rm -f "$S/reason" "$S/trial" "$S/trial_ravenos"
			echo "all checks passed: system $side stays"
			exit 0
		fi
		why="The start partition couldn't be written"
		break
	fi
	sleep 5
done
echo "going back to the old system: $why"
put reason "$why"
sync
systemctl reboot || true
sleep 60
reboot -f

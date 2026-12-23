#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# A/B safety (design-ab-upgrades.md §9 in the app's repo), as root. The drive holds two systems: the running one, and
# a safety copy of the last good one on the spare side. Updates run on the running side as usual; once all has worked
# for 3 hours (Q290) the copy is refreshed in the background. Go back starts the copy, on trial; ravenos-ab-check.sh
# decides if it stays. A kernel or boot-file update arms a trial start of the updated side, with the copy as fallback.
#
#   ravenos-ab.sh status [packages|refresh]   one line of JSON (packages = with the waiting packages; refresh = ask Debian first)
#   ravenos-ab.sh tick               the timer's look (every 15 min): note changes, arm, refresh the copy when due
#   ravenos-ab.sh copy [now]         refresh the safety copy (now = "Copy now", Q292: skip the 3-hour wait)
#   ravenos-ab.sh arm                boot files changed (apt hook): the next restart is a trial of this side
#   ravenos-ab.sh again              after a failed or skipped trial of an update: try the updated side once more
#
# Earlier, unused since Q291 = 2 (everything updates in place), kept for the tests of §7a:
#   ravenos-ab.sh prepare            copy the running system to the spare side and upgrade the copy (the app starts it
#                                    as the unit ravenos-ab-prepare, so it goes on when the app is closed; its current
#                                    stage and a failure's reason are kept in $S for status)
#   ravenos-ab.sh try                restart into the prepared side, on trial
#   ravenos-ab.sh back               restart into the previous system, on trial
#
# Partitions: 1 start (autoboot.txt) · 2 boot A · 3 boot B · 5 system A · 6 system B · 7 data (/data)
set -Eeuo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
PATH=/usr/sbin:/usr/bin:/sbin:/bin

S=/data/ravenos-ab # state, one file per value: spare (none|incomplete|copy|ready|previous|failed), result, reason, when,
#                    stage + error (of the last job), step + pct + started (its progress), klipper_rev (Klipper of the side that was left at the last restart),
#                    seen_fp + seen_at (what runs, since when), copy_fp + copy_klipper (what the copy holds), paused, failed_kind,
#                    copy_ravenos (RavenOS version of the copy), left_ravenos (the version Go back left), trial_ravenos
#                    (the version to put back when a trial fails), ravenos_kept + ravenos_error (for the card)
W=/run/ravenos-ab
rav=/data/printer_data/config/RavenOS # on the shared data partition: not in the copy, moved by Go back (§10a, Q381)
here=$(dirname "$(readlink -f "$0")")
job_err= # set by prepare: a failure is kept for the app, which may not be watching
die() {
	echo "ravenos-ab: $*" >&2
	[ -z "$job_err" ] || { printf '%s\n' "$*" > "$S/error" && rm -f "$S/stage" && sync "$S"; } 2> /dev/null || true
	exit 1
}
# shellcheck source=ravenos-ab-watchdog.sh
. "$here/ravenos-ab-watchdog.sh"
# shellcheck source=ravenos-ab-policy.sh
. "$here/ravenos-ab-policy.sh"
say() { echo "$*"; }
get() { cat "$S/$1" 2> /dev/null || true; }
put() { printf '%s\n' "$2" > "$S/$1.new"; sync "$S/$1.new"; mv "$S/$1.new" "$S/$1"; sync "$S"; }

[ "$(id -u)" = 0 ] || die "needs root"
# Own mount space: services with their own (NetworkManager, logind, bluetooth) would otherwise keep the copy mounted
[ -n "${RAVENOS_AB_NS:-}" ] || RAVENOS_AB_NS=1 exec unshare -m --propagation private bash "$(readlink -f "$0")" "$@"
root=$(findmnt -no SOURCE /)
num=$(cat "/sys/class/block/$(basename "$root")/partition" 2> /dev/null || echo 0)
case "$num" in
	5) side=A other=B; boot=2 sboot=3 sroot=6 ;;
	6) side=B other=A; boot=3 sboot=2 sroot=5 ;;
	*) [ "${1:-}" = status ] && { echo '{"ab":false}'; exit 0; }; die "this drive has one system, not two" ;;
esac
disk=/dev/$(lsblk -no PKNAME "$root" | head -1)
p() { case "$disk" in *[0-9]) echo "${disk}p$1" ;; *) echo "$disk$1" ;; esac; }
id=$(blkid -s PTUUID -o value "$disk")
mountpoint -q /data || die "the data partition isn't mounted"
mkdir -p "$S"

normal() { # the side a normal start uses
	mkdir -p "$W/start"
	mount -o ro "$(p 1)" "$W/start"
	local n
	n=$(sed -n '/^\[tryboot\]/q; s/^boot_partition=//p' "$W/start/autoboot.txt" | tr -d '\r')
	umount "$W/start"
	[ "$n" = 2 ] && echo A || echo B
}
stage() { say "$*"; put stage "$*"; }
# Progress for the app: step (copy|list|download|install|check) and pct = the whole prepare, 0–100.
# Weights from the test bench (Pi 4, USB SSD): the copy is most of the time when few packages wait.
progress() { put step "$1"; put pct "$2"; }
span() { # $1 from, $2 to, $3 done, $4 total → pct within that span
	local t=$4
	[ "$t" -gt 0 ] || t=1
	local d=$(($3 > t ? t : $3))
	echo $(($1 + ($2 - $1) * d / t))
}
kb() { du -sck "$@" 2> /dev/null | awk 'END { print $1 + 0 }' || true; } # size in kB, 0 when missing
tick= # called every 2 s while a guarded job runs
copy_tick() { # bytes on the copy against the running system's
	local have
	have=$(df --output=used -k "$W/new" 2> /dev/null | tail -1 | tr -d ' ')
	[[ "$have" =~ ^[0-9]+$ ]] && progress copy "$(span 0 55 "$have" "$copy_total")"
}
apt_tick() { # apt's own status lines: dlstatus:… / pmstatus:pkg:percent:message
	local l kind pc msg
	l=$(tail -n 1 "$W/apt-status" 2> /dev/null) || return 0
	kind=${l%%:*}
	pc=$(cut -d: -f3 <<< "$l" | cut -d. -f1)
	[[ "$pc" =~ ^[0-9]+$ ]] || pc=0
	msg=$(cut -d: -f4- <<< "$l")
	case "$kind" in
		dlstatus) progress download "$(span 60 70 "$pc" 100)"; put stage "Downloading packages… $msg" ;;
		pmstatus) progress install "$(span 70 95 "$pc" 100)"; put stage "Installing in the copy: $msg" ;;
	esac
}
klipper_rev() { # the running system's Klipper commit, read as the printer's user (git refuses root in a user's folder)
	local u h
	u=$(stat -c %U /data/printer_data 2> /dev/null) || return 0
	h=$(getent passwd "$u" | cut -d: -f6)
	[ -d "$h/klipper" ] && runuser -u "$u" -- git -C "$h/klipper" rev-parse HEAD 2> /dev/null || true
}
ravenos_rev() { [ -d "$rav/.git" ] && ravenos_owner_run "$here/ravenos-ab-policy.sh" "$rav" ravenos_folder_rev "$rav" 2> /dev/null || true; }
# move the RavenOS folder to version $1; the files kept as the user changed them (or why it couldn't) go to the card
ravenos_to() {
	local v=$1 out
	[ -n "$v" ] && [ -d "$rav/.git" ] || return 0
	mkdir -p "$W"
	rm -f "$S/ravenos_kept" "$S/ravenos_error"
	if out=$(ravenos_owner_run "$here/ravenos-ab-policy.sh" "$rav" ravenos_folder_move "$rav" "$v" 2> "$W/ravenos-err"); then
		[ -z "$out" ] || put ravenos_kept "$out"
	else
		put ravenos_error "$(tail -n 1 "$W/ravenos-err")"
	fi
	return 0
}
klipper_state() { curl -fsS -m 5 localhost:7125/printer/info 2> /dev/null | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["result"]["state"])' 2> /dev/null || echo none; }
printing() {
	local st
	st=$(curl -fsS -m 5 'localhost:7125/printer/objects/query?print_stats' 2> /dev/null | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["result"]["status"]["print_stats"]["state"])' 2> /dev/null || true)
	[ "$st" = printing ] || [ "$st" = paused ]
}
idle_or_die() { ! printing || die "a print is running. Try again when it has finished"; }
# The start partition and the trial note tell the state (the bootloader's tryboot flag stays set after a trial that
# was kept, until the next restart, so it can't be used here):
#   armed  a boot-file update waits for its trial start: normal start = the safety copy, note "update <this side>"
#   tried  this side runs on trial and ravenos-ab-check.sh hasn't kept it yet: the normal start is the other side
#          (and the note was written after this start: before it, this start IS that trial)
armed() {
	[ "$(get trial)" = "update $side" ] && [ "$(normal)" = "$other" ] &&
		[ "$(stat -c %Y "$S/trial")" -gt "$(awk '/^btime/ { print $2 }' /proc/stat)" ]
}
tried() { [ "$(normal)" != "$side" ] && ! armed; }
settled_or_die() {
	! armed || die "a system update waits for its restart. Restart the Pi first"
	[ "$(normal)" = "$side" ] || die "the running system is still on trial. Wait until its checks are done"
}

# A long job that gives way to a print: heavy drive and processor work can stop a print ("Timer too close").
# give_way=stop ends the job; give_way=pause holds it (SIGSTOP) until the print has ended, then it carries on.
job=
give_way=stop
guarded() {
	setsid nice -n 19 ionice -c 3 "$@" < /dev/null &
	job=$!
	while kill -0 "$job" 2> /dev/null; do
		if printing; then
			[ "$give_way" = pause ] || die "a print was started, so the upgrade stopped. Start it again after the print"
			kill -STOP -- "-$job" 2> /dev/null || true
			put paused 1
			while printing && kill -0 "$job" 2> /dev/null; do sleep 15; done
			rm -f "$S/paused"
			kill -CONT -- "-$job" 2> /dev/null || true
		fi
		[ -z "$tick" ] || $tick || true
		sleep 2
	done
	local rc=0
	wait "$job" || rc=$?
	job=
	return $rc
}
cleanup() {
	rm -f "$S/paused"
	[ -z "$job" ] || { kill -CONT -- "-$job" 2> /dev/null || true; kill -TERM -- "-$job" 2> /dev/null || true; sleep 1; kill -KILL -- "-$job" 2> /dev/null || true; }
	local i
	for i in 1 2 3 4 5; do
		mountpoint -q "$W/new" || break
		umount -R "$W/new" 2> /dev/null && break
		sleep 1
	done
}

# the copy in $1 (spare root, its boot partition mounted on boot/firmware) starts from its own partitions
adjust() {
	local n=$1 fs="$1/etc/fstab"
	# a copy that freezes before systemd must be restarted by the watchdog (Q259), also when this side has no line yet
	ravenos_kernel_watchdog "$n/boot/firmware/config.txt" || true
	sed -i "s|PARTUUID=$id-0$num\b|PARTUUID=$id-0$sroot|; s|PARTUUID=$id-0$boot\b|PARTUUID=$id-0$sboot|" "$fs" "$n/boot/firmware/cmdline.txt"
	grep -q "root=PARTUUID=$id-0$sroot\b" "$n/boot/firmware/cmdline.txt" || die "cmdline.txt of the copy is wrong"
	grep -q "^PARTUUID=$id-0$sroot[[:space:]]*/[[:space:]]" "$fs" && grep -q "^PARTUUID=$id-0${sboot}[[:space:]]*/boot/firmware" "$fs" || die "fstab of the copy is wrong"
	install -m 755 "$here/ravenos-ab-check.sh" "$n/usr/local/sbin/ravenos-ab-check"
}
fsck_spare() {
	local rc=0
	e2fsck -fp "$(p $sroot)" > /dev/null || rc=$? # 1 = small things put right
	[ "$rc" -lt 8 ] || die "the spare side couldn't be checked (e2fsck $rc)"
	[ "$rc" -le 1 ] || die "the spare side has drive errors (e2fsck $rc)"
}

# What the running system holds: packages, the programs in the printer user's home (git commits; Klipper, Moonraker,
# Katapult, … whatever is there) and the boot files. printer_data and RavenOS are on the data partition: not in it.
fingerprint() {
	local u h d
	u=$(stat -c %U /data/printer_data 2> /dev/null) || u=
	h=$( [ -z "$u" ] || getent passwd "$u" | cut -d: -f6)
	{
		dpkg-query -W -f '${Package} ${Version}\n' 2> /dev/null | sort
		if [ -n "$h" ]; then
			for d in "$h"/*/; do
				[ -e "$d/.git" ] && echo "${d%/} $(HOME=$h setpriv --reuid="$u" --regid="$u" --init-groups git -C "$d" rev-parse HEAD 2> /dev/null)" # setpriv: no PAM session lines in the journal
			done
			for d in "$h"/mainsail "$h"/fluidd; do [ ! -f "$d/index.html" ] || stat -c '%n %s %Y' "$d/index.html"; done
		fi
		boot_files | xargs -r stat -c '%n %s %Y'
		echo "ravenos $(ravenos_rev)" # a RavenOS update starts the 3-hour wait too (§10a)
	} | sha1sum | cut -c1-16
}
boot_files() { find /boot/firmware -maxdepth 1 -type f \( -name 'kernel*.img' -o -name 'initramfs*' -o -name '*.dtb' -o -name config.txt -o -name cmdline.txt \) | sort; }
# boot files written after this start: a kernel or firmware update that hasn't been started yet
boot_changed() {
	local booted f
	booted=$(awk '/^btime/ { print $2 }' /proc/stat)
	for f in $(boot_files); do [ "$(stat -c %Y "$f")" -le "$booted" ] || return 0; done
	return 1
}
write_autoboot() { # $1 normal start partition, $2 trial start partition
	mkdir -p "$W/start"
	mount "$(p 1)" "$W/start"
	printf '[all]\ntryboot_a_b=1\nboot_partition=%s\n[tryboot]\nboot_partition=%s\n' "$1" "$2" > "$W/start/autoboot.new"
	sync "$W/start/autoboot.new"
	mv "$W/start/autoboot.new" "$W/start/autoboot.txt"
	sync -f "$W/start/autoboot.txt"
	local ok=0
	grep -qx "boot_partition=$1" "$W/start/autoboot.txt" || ok=1
	umount "$W/start"
	return $ok
}

# Refresh the safety copy: only changed files, at the lowest priority, paused while a print runs.
copy_spare() {
	local n="$W/new" t0 rc=0
	job_err=1
	rm -f "$S/error" "$S/stage"
	put started "$(date +%s)"
	progress copy 0
	settled_or_die
	for d in "$(p $sroot)" "$(p $sboot)"; do ! findmnt -n "$d" > /dev/null || die "the spare side is in use"; done
	trap cleanup EXIT
	trap 'exit 1' HUP INT TERM PIPE
	local fp kl rv
	fp=$(fingerprint)
	kl=$(klipper_state)
	rv=$(ravenos_rev)
	put spare incomplete
	stage "Making the safety copy of system $side on side $other…"
	mkdir -p "$n"
	# an empty or broken spare side gets a new file system; otherwise only the differences are written
	local frc=0
	e2fsck -fp "$(p $sroot)" > /dev/null 2>&1 || frc=$? # 1 = small things put right, 4+ = not usable (or no file system)
	if [ "$frc" -ge 4 ] || ! mount "$(p $sroot)" "$n"; then
		mkfs.ext4 -q -F -L "system$other" "$(p $sroot)"
		mount "$(p $sroot)" "$n"
	fi
	give_way=pause
	: > "$W/rsync-progress"
	tick=rsync_tick
	guarded bash -c 'exec rsync -aHAXx --delete --numeric-ids --no-inc-recursive --info=progress2 --exclude=/var/swap --exclude="/var/cache/apt/archives/*.deb" --exclude="/var/tmp/*" / "$1/" > "$2"' _ "$n" "$W/rsync-progress" ||
		die "the copy failed"
	tick=
	mkdir -p "$n/boot/firmware"
	if ! mount "$(p $sboot)" "$n/boot/firmware" 2> /dev/null; then
		mkfs.vfat -F 32 -n "BOOT$other" "$(p $sboot)" > /dev/null
		mount "$(p $sboot)" "$n/boot/firmware"
	fi
	progress check 92
	put stage "Copying the boot files…"
	guarded rsync -rt --delete --modify-window=2 /boot/firmware/ "$n/boot/firmware/" || die "the copy of the boot files failed"
	# an update during the copy (Mainsail, apt) leaves a mix of old and new: not a safety copy
	[ "$(fingerprint)" = "$fp" ] && ! boot_changed || die "the system changed while it was copied (an update?). The copy is made again later"
	adjust "$n"
	put stage "Checking the copy…"
	[ -x "$n/sbin/init" ] && [ -s "$n/boot/firmware/config.txt" ] && ls "$n"/boot/firmware/kernel*.img > /dev/null 2>&1 || die "the copy isn't complete"
	sync
	umount -R "$n"
	fsck_spare
	put copy_fp "$fp"
	[ "$(get seen_fp)" = "$fp" ] || { put seen_fp "$fp"; put seen_at "$(date +%s)"; } # the page reads the cached look
	put copy_klipper "$kl"
	put copy_ravenos "$rv"
	rm -f "$S/left_ravenos" "$S/ravenos_kept" "$S/ravenos_error" # the side Go back left is gone now
	put spare copy
	put when "$(date +%s)"
	rm -f "$S/stage" "$S/failed_kind"
	progress done 100
	trap - EXIT
	say "The safety copy on side $other is up to date."
}
rsync_tick() { # rsync's overall line: "  1,234,567  45%  12.3MB/s  0:01:02 (xfr#…, to-chk=…/…)"
	# files checked, not rsync's byte %: only changes are written, so the byte % stops far below 100
	local left total
	read -r left total < <(tail -c 400 "$W/rsync-progress" 2> /dev/null | grep -o 'to-chk=[0-9]*/[0-9]*' | tail -1 | tr -c '0-9\n' ' ') || true
	[[ "$left" =~ ^[0-9]+$ && "$total" =~ ^[0-9]+$ ]] && progress copy "$(span 0 90 $((total - left)) "$total")"
	return 0
}

# The timer's look. Quiet when there's nothing to do.
tick_once() {
	tried && return 0 # a trial start: ravenos-ab-check.sh is busy with it
	! systemctl is-active -q r3dtech-install 2> /dev/null || return 0 # never copy a half-finished install
	[ "$(normal)" = "$side" ] || return 0 # armed: the update waits for its restart
	# an update of the boot files that hasn't been started yet never goes into the copy: arm it, or (no copy to fall
	# back on yet) wait for the next restart
	if boot_changed; then arm || true; return 0; fi
	local fp now due
	fp=$(fingerprint)
	now=$(date +%s)
	[ "$fp" = "$(get seen_fp)" ] || { put seen_fp "$fp"; put seen_at "$now"; }
	due=$(ravenos_ab_due "$(get spare)" "$fp" "$(get copy_fp)" "$(get seen_at)" "$now" "$RAVENOS_AB_WAIT")
	case "$due" in
		now) ! printing || return 0 ;;
		due) ! printing && copy_ok || return 0 ;;
		*) return 0 ;;
	esac
	copy_spare
}
copy_ok() { # Klipper fine, or as it was at the last copy; Moonraker answering
	curl -fsS -m 5 -o /dev/null localhost:7125/server/info 2> /dev/null || return 1
	local st
	st=$(klipper_state)
	[ "$st" = ready ] || [ "$st" = "$(get copy_klipper)" ]
}

# Boot files changed: the next restart, whatever starts it, is a trial of this side; the safety copy is the fallback.
arm() {
	tried && return 0
	[ "$(normal)" = "$side" ] || return 0 # armed already, or a trial still running
	boot_changed || return 0
	case "$(get spare)" in copy | previous) ;; *) say "no safety copy to fall back on: not armed"; return 1 ;; esac
	put klipper "$(klipper_state)"
	local gw
	gw=$(ip route show default | awk '{print $3; exit}')
	if [ -n "$gw" ] && ping -c 2 -W 2 "$gw" > /dev/null 2>&1; then put network ping; else put network route; fi
	rm -f "$S/result" "$S/reason" "$S/checks" "$S/trial_ravenos" "$S/left_ravenos" "$S/ravenos_kept" "$S/ravenos_error" # nothing of RavenOS moves for this trial; an earlier Go back note is history
	put trial "update $side"
	write_autoboot "$sboot" "$boot" || die "the start partition couldn't be written"
	mkdir -p /run/systemd
	echo "0 tryboot" > /run/systemd/reboot-param # used by every systemd restart (Mainsail's button too)
	say "The system update will be tried at the next restart. If it fails, the Pi starts the safety copy."
}

prepare() {
	local n="$W/new"
	job_err=1
	rm -f "$S/error" "$S/stage"
	put started "$(date +%s)"
	progress copy 0
	idle_or_die
	settled_or_die
	for d in "$(p $sroot)" "$(p $sboot)"; do ! findmnt -n "$d" > /dev/null || die "the spare side is in use"; done
	trap cleanup EXIT
	trap 'exit 1' HUP INT TERM PIPE
	put spare incomplete
	stage "Copying system $side to the spare side $other…"
	mkfs.ext4 -q -F -L "system$other" "$(p $sroot)"
	mkfs.vfat -F 32 -n "BOOT$other" "$(p $sboot)" > /dev/null
	mkdir -p "$n"
	mount "$(p $sroot)" "$n"
	# what will be copied: the running system without swap file and package cache (kB)
	copy_total=$(($(df --output=used -k / | tail -1) - $(kb /var/swap) - $(kb /var/cache/apt/archives/*.deb)))
	tick=copy_tick
	# -x: only the system partition, so not /data, printer_data, /boot/firmware, /proc …
	guarded rsync -aHAXx --numeric-ids --exclude=/var/swap --exclude='/var/cache/apt/archives/*.deb' --exclude='/var/tmp/*' / "$n/" || die "the copy failed"
	mount "$(p $sboot)" "$n/boot/firmware"
	guarded rsync -rt --modify-window=2 /boot/firmware/ "$n/boot/firmware/" || die "the copy of the boot files failed"
	adjust "$n"

	stage "Upgrading the copy. The running system isn't touched…"
	mount -t proc proc "$n/proc"
	mount -t sysfs -o ro sysfs "$n/sys"
	mount --rbind /dev "$n/dev"
	mount --make-rslave "$n/dev"
	mount -t tmpfs -o mode=755 tmpfs "$n/run" # an empty /run: package scripts see no running services
	if [ -L "$n/etc/resolv.conf" ]; then
		local r
		r=$(readlink -m /etc/resolv.conf)
		mkdir -p "$n$(dirname "$r")"
		cp "$r" "$n$r"
	fi
	printf '#!/bin/sh\nexit 101\n' > "$n/usr/sbin/policy-rc.d"
	chmod 755 "$n/usr/sbin/policy-rc.d"
	tick=
	progress list 56
	put stage "Reading Debian's package list…"
	guarded chroot "$n" apt-get -q update || die "Debian's package list couldn't be read. Is the internet there?"
	progress download 60
	: > "$W/apt-status"
	tick=apt_tick
	guarded chroot "$n" apt-get -q -y -o APT::Status-Fd=3 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold full-upgrade 3> "$W/apt-status" || die "the package upgrade failed in the copy. The running system is unchanged"
	chroot "$n" apt-get -q clean
	[ -z "$(chroot "$n" dpkg --audit)" ] || die "some packages aren't fully installed in the copy"
	tick=
	rm -f "$n/usr/sbin/policy-rc.d"
	progress check 96
	put stage "Checking the copy…"
	[ -x "$n/sbin/init" ] && [ -s "$n/boot/firmware/config.txt" ] && [ -s "$n/boot/firmware/kernel8.img" ] || die "the copy isn't complete"
	sync
	umount -R "$n"
	fsck_spare
	put spare ready
	put when "$(date +%s)"
	rm -f "$S/result" "$S/reason" "$S/stage"
	progress done 100
	trap - EXIT
	say "System $other is ready. Nothing changes until the Pi restarts into it."
}

trial() { # $1 = upgrade|back
	idle_or_die
	settled_or_die
	local gw user_pd
	put klipper "$(klipper_state)"
	put klipper_rev "$(klipper_rev)"
	gw=$(ip route show default | awk '{print $3; exit}')
	if [ -n "$gw" ] && ping -c 2 -W 2 "$gw" > /dev/null 2>&1; then put network ping; else put network route; fi
	user_pd=/data/printer_data
	say "Keeping a copy of the config and the database…"
	systemctl stop moonraker
	mkdir -p "$S/before"
	if ! rsync -a --delete "$user_pd/config" "$user_pd/database" "$S/before/"; then
		systemctl start moonraker
		die "the config couldn't be copied"
	fi
	# §10a: Go back takes RavenOS to the copy's version; trying the updated system again takes it to the version Go
	# back left. A failed trial puts back trial_ravenos (ravenos-ab-check.sh).
	local rv
	rv=$(ravenos_rev)
	rm -f "$S/trial_ravenos"
	case "$1" in
		back) # to the safety copy: its version; to the side you left after a Go back ("previous"): the version left there
			local to
			if [ "$(get spare)" = previous ]; then to=$(get left_ravenos); else to=$(get copy_ravenos); fi
			[ -z "$to" ] || { put left_ravenos "$rv"; put trial_ravenos "$rv"; ravenos_to "$to"; } ;;
		update) [ -z "$(get left_ravenos)" ] || { put trial_ravenos "$rv"; ravenos_to "$(get left_ravenos)"; } ;;
	esac
	rm -f "$S/result" "$S/reason" "$S/checks"
	put trial "$1 $other"
	sync
	say "Restarting into system $other, on trial…"
	systemctl reboot --reboot-argument="0 tryboot"
}

# Moonraker calls copy/back/again and must get its answer at once: the checks run here, the work in its own unit, so it
# goes on when Moonraker stops (a restart stops Moonraker first) or the page is closed.
detach() {
	[ -z "${RAVENOS_AB_DETACHED:-}" ] || return 0
	rm -f "$S/error"
	systemd-run -q --collect --unit="ravenos-ab-do-$1" -E RAVENOS_AB_DETACHED=1 /usr/local/sbin/ravenos-ab "$@" ||
		die "couldn't start it (is one already running?)"
	exit 0
}

case "${1:-}" in
status)
	[ "${2:-}" != refresh ] || apt-get -q update > /dev/null 2>&1 || true
	# the package list takes seconds: only when asked (the app's old upgrade card); the System safety page asks often
	sim=
	[ -z "${2:-}" ] || sim=$(apt-get -s -q full-upgrade 2> /dev/null || true)
	tr=$(get trial)
	# a prepare holds the lock while it runs
	prep=false
	exec 9> "$S/lock"
	flock -n 9 || prep=true
	exec 9>&-
	# going back to a side with an older Klipper: its boards' firmware may be refused (design §5)
	kc=false
	old=$(get klipper_rev)
	if [ "$(get spare)" = previous ] && [ -n "$old" ]; then
		cur=$(klipper_rev)
		[ -z "$cur" ] || [ "$cur" = "$old" ] || kc=true
	fi
	fp=$(get seen_fp) # from the timer's last look: the page asks often, the full look takes a second
	[ -n "$fp" ] || fp=$(fingerprint)
	due=$(ravenos_ab_due "$(get spare)" "$fp" "$(get copy_fp)" "$(get seen_at)" "$(date +%s)" "$RAVENOS_AB_WAIT")
	arm_=false
	armed && arm_=true
	bc=false
	boot_changed && bc=true
	SIDE=$side TRIED=$(tried && echo true || echo false) ARMED=$arm_ BC=$bc DUE=$due SEEN=$(get seen_at) WAIT=$RAVENOS_AB_WAIT PAUSED=$(get paused) FK=$(get failed_kind) SPARE=$(get spare) RESULT=$(get result) REASON=$(get reason) WHEN=$(get when) TRIAL=$tr PK=$(sed -n 's/^Inst \([^ ]*\).*/\1/p' <<< "$sim") \
		PREP=$prep STAGE=$(get stage) ERR=$(get error) KC=$kc STEP=$(get step) PCT=$(get pct) STARTED=$(get started) CHECKS=$(get checks) RKEPT=$(get ravenos_kept) RERR=$(get ravenos_error) python3 -I -c 'import json,os
e=os.environ; w=e["WHEN"]
num=lambda k: int(e[k]) if e[k].isdigit() else None
seen=num("SEEN")
print(json.dumps({"ab":True,"side":e["SIDE"],"onTrial":e["TRIED"]=="true","armed":e["ARMED"]=="true","bootChanged":e["BC"]=="true",
  "due":e["DUE"],"nextCopy":seen+int(e["WAIT"]) if seen and e["DUE"]=="wait" else None,"paused":e["PAUSED"]=="1","failedKind":e["FK"],"trial":e["TRIAL"],"spare":e["SPARE"] or "none","result":e["RESULT"],"reason":e["REASON"],"when":int(w) if w else None,"packages":e["PK"].split(),
  "preparing":e["PREP"]=="true","stage":e["STAGE"],"error":e["ERR"],"klipperChanged":e["KC"]=="true",
  "step":e["STEP"],"pct":num("PCT"),"started":num("STARTED"),"checks":num("CHECKS"),"ravenosKept":[l for l in e["RKEPT"].splitlines() if l],"ravenosError":e["RERR"],"uptime":int(float(open("/proc/uptime").read().split()[0]))}))'
	;;
tick)
	exec 9> "$S/lock"
	flock -n 9 || exit 0
	# newer A/B scripts after a RavenOS update come with the System page's Install (§10b, Q382 = 2), not from here
	tick_once
	;;
copy)
	exec 9> "$S/lock"
	flock -n 9 || die "the safety copy is already being made"
	[ "${2:-}" = now ] || die "usage: ravenos-ab.sh copy now"
	! printing || die "a print is running. Make the copy when it has finished"
	! boot_changed || die "a system update waits for its restart. Restart the Pi first; the copy is made after that"
	settled_or_die
	[ -n "${RAVENOS_AB_DETACHED:-}" ] || { exec 9>&-; detach copy now; }
	copy_spare
	;;
arm) exec 9> "$S/lock"; flock -w 600 9 || die "busy"; arm ;;
again)
	[ "$(get spare)" = failed ] && [ "$(get failed_kind)" = update ] || die "there's no updated system to try again"
	idle_or_die
	settled_or_die
	detach again
	job_err=1
	trial update
	;;
prepare) exec 9> "$S/lock"; flock -n 9 || die "an upgrade is already being prepared"; prepare ;;
try) [ "$(get spare)" = ready ] || die "no upgraded system is ready"; trial upgrade ;;
back)
	idle_or_die
	if armed; then # the safety copy is already the normal start: a plain restart goes there
		put reason "You went back to the safety copy before the update was tried"
		# §10a: RavenOS to the copy's version too; "Try the updated system" brings the newer one back
		if [ -n "$(get copy_ravenos)" ]; then
			systemctl stop moonraker klipper 2> /dev/null || true
			put left_ravenos "$(ravenos_rev)"
			rm -f "$S/trial_ravenos"
			ravenos_to "$(get copy_ravenos)"
		fi
		rm -f /run/systemd/reboot-param
		systemctl reboot
		exit 0
	fi
	case "$(get spare)" in copy | previous) ;; *) die "there's no safety copy to go back to" ;; esac
	settled_or_die
	detach back
	job_err=1
	trial back
	;;
*) die "usage: ravenos-ab.sh status [refresh] | tick | copy now | arm | again | back | prepare | try" ;;
esac

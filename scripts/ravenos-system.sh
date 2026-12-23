#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS system parts (T9, design-t9 §2), as root. Used by a new install (r3dtech-install.sh, piece "RavenOS system
# parts") and by retire-ratos.sh system on a printer that leaves its older setup. Every step checks first: running it again
# changes nothing.
#
#   sudo ravenos-system.sh [user]     user = the printer user (default: $SUDO_USER, else pi)
#
#   - VAOC camera name /dev/RavenOS/vaoc-camera (udev), used by crowsnest.conf and [raven_vaoc_camera]
#   - /dev/vcio for the video group (udev), so Moonraker can read the Pi's low-voltage warning
#   - logs kept after a restart, at most 100 MB
#   - nginx: the box "VAOC calibration not done yet" can open the VAOC page
#   - camera watchdog ravenos-watchdog.service, only when crowsnest is installed
#   - ModemManager off: it grabs the boards' USB serial ports
#   - SSD on an ASMedia USB adapter (174c:55aa, e.g. Argon cases): plain USB mode, its fast mode (UAS) loses the SSD
#   - Argon case on a Pi 4: the fan follows the temperature (ravenos-fan.service)
#   - Pi 5 / CM5 fan: starts at 30 °C instead of 50 °C (config.txt, next restart)
#   - A/B drive (two systems): the check that keeps a new system or goes back (ravenos-ab-check.service), and the
#     background safety copy (ravenos-ab-copy.timer, apt hook, sudoers line for Moonraker's System safety page)
#   - screen rotation tool (ravenos-screen, sudoers line for Moonraker's System page), only with KlipperScreen
#   - RavenOS logo and info lines at login (ravenos-login.sh) instead of Debian's text
#   - the System page's "Install" for new system parts after a RavenOS update (ravenos-parts, sudoers line; §10b)
set -euo pipefail

die() { echo "ravenos-system: $*" >&2; exit 1; }
# shellcheck source=ravenos-ab-watchdog.sh
. "$(dirname "$(readlink -f "$0")")/ravenos-ab-watchdog.sh"
[ "$(id -u)" = 0 ] || die "needs root: sudo $0"
user="${1:-${SUDO_USER:-pi}}"
home=$(getent passwd "$user" | cut -d: -f6)
[ -n "$home" ] || die "no user $user"
ravenos="$home/printer_data/config/RavenOS"
[ -d "$ravenos" ] || die "no RavenOS folder in $home/printer_data/config"

# VAOC camera (Rat Rig VAOC Camera, USB 1bcf:28c6): a fixed name, /dev/videoN changes between boots
rule=/etc/udev/rules.d/97-ravenos-vaoc.rules
want='SUBSYSTEM=="video4linux", ENV{ID_VENDOR_ID}=="1bcf", ENV{ID_MODEL_ID}=="28c6", ENV{ID_USB_MODEL}=="Rat_Rig_VAOC_Camera", ATTR{index}=="0", ACTION=="add", SYMLINK+="RavenOS/vaoc-camera"'
if [ "$(cat "$rule" 2> /dev/null)" != "$want" ]; then
	printf '%s\n' "$want" > "$rule"
	udevadm control --reload
	udevadm trigger --action=add --subsystem-match=video4linux || true
	udevadm settle || true
	echo "udev: VAOC camera = /dev/RavenOS/vaoc-camera"
fi

# Moonraker reads the Pi's low-voltage and throttling warnings through /dev/vcio, which the newer Raspberry Pi OS keeps
# for root ("Permission denied: '/dev/vcio'"). The video group gets it, as for the Pi's other /dev/vcio_* files.
rule=/etc/udev/rules.d/97-ravenos-vcio.rules
want='KERNEL=="vcio", GROUP="video", MODE="0660"'
if [ "$(cat "$rule" 2> /dev/null)" != "$want" ]; then
	printf '%s\n' "$want" > "$rule"
	udevadm control --reload
	udevadm trigger --action=change --name-match=/dev/vcio || true
	udevadm settle || true
	echo "Low-voltage warnings: Moonraker can read them from its next restart"
fi

# Raspberry Pi OS keeps the logs in memory only (40-rpi-volatile-storage.conf), so a crash leaves no trace. On the drive,
# at most 100 MB. Logs you set up yourself under a later file name still win.
jconf=/etc/systemd/journald.conf.d/60-ravenos.conf
want='# RavenOS: keep the logs after a restart (written by ravenos-system.sh)
[Journal]
Storage=persistent
SystemMaxUse=100M'
if [ "$(cat "$jconf" 2> /dev/null)" != "$want" ]; then
	mkdir -p "${jconf%/*}"
	printf '%s\n' "$want" > "$jconf"
	systemctl restart systemd-journald || true
	journalctl --flush || true
	echo "Logs are kept after a restart"
fi

# "Yes" in the box "VAOC calibration not done yet" opens the VAOC page (Q623): nginx adds our small script (pages/open-page.js)
# to the web interface's start page. Mainsail's own files stay as they are. Only in the site file RavenOS wrote.
site=/etc/nginx/sites-available/r3dtech
tag='<script src="/r3dtech/open-page.js"></script>'
if [ -f "$site" ] && ! grep -qF "$tag" "$site" && grep -q '^    location = /index.html { ' "$site"; then
	old=$(cat "$site")
	sed -i "s|^    location = /index.html { |&sub_filter '</head>' '$tag</head>'; |" "$site"
	if nginx -t -q 2> /dev/null; then
		systemctl reload nginx 2> /dev/null || true
		echo "Mainsail: the VAOC box can open the VAOC page"
	else
		printf '%s\n' "$old" > "$site"
		echo "nginx didn't accept the VAOC page line, put back as it was" >&2
	fi
fi
# our pages and scripts (open-page.js, skew-form.js, VAOC, Analysis): the browser asks the Pi each time whether they
# changed, so a RavenOS update shows at once (without it a browser kept an old open-page.js for hours, 2026-12-22)
if [ -f "$site" ] && grep -q '^    location /r3dtech/ { ' "$site" && ! grep -q '^    location /r3dtech/ { .*Cache-Control' "$site"; then
	old=$(cat "$site")
	sed -i 's|^    location /r3dtech/ { .*[^}]|& add_header Cache-Control "no-cache";|' "$site"
	if nginx -t -q 2> /dev/null; then
		systemctl reload nginx 2> /dev/null || true
		echo "Mainsail: RavenOS pages always up to date"
	else
		printf '%s\n' "$old" > "$site"
		echo "nginx didn't accept the RavenOS pages line, put back as it was" >&2
	fi
fi

# camera watchdog: restarts crowsnest at boot until the cameras answer (only useful with crowsnest)
if [ -e /etc/systemd/system/crowsnest.service ] || systemctl cat crowsnest > /dev/null 2>&1; then
	unit=/etc/systemd/system/ravenos-watchdog.service
	body="[Unit]
Description=RavenOS camera watchdog (restarts crowsnest at boot until the cameras answer)
After=network-online.target moonraker.service
Wants=network-online.target

[Service]
Type=simple
User=$user
ExecStart=/usr/bin/python3 -I $ravenos/scripts/ravenos-watchdog.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target"
	if [ "$(cat "$unit" 2> /dev/null)" != "$body" ]; then
		printf '%s\n' "$body" > "$unit"
		systemctl daemon-reload
		echo "ravenos-watchdog installed"
	fi
	systemctl enable -q --now ravenos-watchdog
fi

# ModemManager probes every new USB serial port and can block a board's port for seconds
if systemctl is-enabled ModemManager > /dev/null 2>&1; then
	systemctl disable -q --now ModemManager || true
	echo "ModemManager off"
fi

# USB-SATA adapter 174c:55aa: in fast USB mode (UAS) the SSD hung on a PC and dropped off a Pi 4 after 10 minutes
# (2026-12-10), so plain USB storage. The app writes this too when it prepares such an SSD.
cmdline=/boot/firmware/cmdline.txt
argon=
for d in /sys/bus/usb/devices/*; do
	[ "$(cat "$d/idVendor" 2> /dev/null):$(cat "$d/idProduct" 2> /dev/null)" = 174c:55aa ] || continue
	if [ "$(cat "$d/manufacturer" 2> /dev/null)" = Argon ]; then argon=1; fi
	if [ -f "$cmdline" ] && ! grep -q 'usb-storage\.quirks=' "$cmdline"; then
		line="usb-storage.quirks=174c:55aa:u $(tr -d '\n' < "$cmdline")"
		printf '%s\n' "$line" > "$cmdline.new"
		sync
		mv "$cmdline.new" "$cmdline"
		sync
		echo "SSD adapter: plain USB mode from the next restart"
	fi
done

# Argon case on a Pi 4, recognised by its SSD adapter: the fan only runs when the Pi tells it to, over I2C
if [ -n "$argon" ] && grep -q 'Raspberry Pi 4' /proc/device-tree/model 2> /dev/null; then
	if ! grep -q '^dtparam=i2c_arm=on' /boot/firmware/config.txt; then
		printf '\n[all]\ndtparam=i2c_arm=on\n' >> /boot/firmware/config.txt
	fi
	echo i2c-dev > /etc/modules-load.d/ravenos-i2c.conf
	[ -e /dev/i2c-1 ] || dtparam i2c_arm=on || true
	modprobe i2c-dev || true
	unit=/etc/systemd/system/ravenos-fan.service
	body="[Unit]
Description=RavenOS case fan (Argon case)
StartLimitIntervalSec=0

[Service]
Type=simple
User=$user
SupplementaryGroups=i2c
ExecStart=/usr/bin/python3 -I $ravenos/scripts/ravenos-fan.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target"
	if [ "$(cat "$unit" 2> /dev/null)" != "$body" ]; then
		printf '%s\n' "$body" > "$unit"
		systemctl daemon-reload
		echo "Argon case: fan follows the temperature"
	fi
	systemctl enable -q --now ravenos-fan
fi

# Pi 5 / CM5 fan (Q19, start 30 °C, user 2026-12-12): the kernel starts it at 50 °C, which an idle Pi 5 never reaches.
# The app writes the same lines to a new drive (core PI5_FAN_LINES); this is for a Pi set up before that. A fan line
# that's already there (ours or the user's) is left alone.
if grep -qE 'Raspberry Pi 5|Compute Module 5' /proc/device-tree/model 2> /dev/null && ! grep -q '^dtparam=fan_temp0=' /boot/firmware/config.txt; then
	printf '\n[pi5]\ndtparam=fan_temp0=30000\ndtparam=fan_temp0_hyst=5000\ndtparam=fan_temp0_speed=125\n[all]\n' >> /boot/firmware/config.txt
	sync
	echo "Pi 5 fan: starts at 30 °C from the next restart"
fi

# A/B drive: the system runs from partition 5 or 6 (design-ab-upgrades.md). The check script is copied into the system,
# because the RavenOS folder is on the data partition, and that may be what's broken.
rootpart=$(cat "/sys/class/block/$(basename "$(findmnt -no SOURCE /)")/partition" 2> /dev/null || true)
if { [ "$rootpart" = 5 ] || [ "$rootpart" = 6 ]; } && mountpoint -q /data; then
	install -m 755 "$ravenos/scripts/ravenos-ab-check.sh" /usr/local/sbin/ravenos-ab-check
	unit=/etc/systemd/system/ravenos-ab-check.service
	# early and IgnoreOnIsolate: it must also run when the start ends in emergency mode
	body="[Unit]
Description=RavenOS A/B check (keeps a new system or goes back to the old one)
DefaultDependencies=no
After=systemd-remount-fs.service
Conflicts=shutdown.target
Before=shutdown.target
IgnoreOnIsolate=yes

[Service]
Type=simple
ExecStart=/usr/local/sbin/ravenos-ab-check

[Install]
WantedBy=sysinit.target"
	if [ "$(cat "$unit" 2> /dev/null)" != "$body" ]; then
		printf '%s\n' "$body" > "$unit"
		systemctl daemon-reload
		echo "A/B check installed"
	fi
	systemctl enable -q ravenos-ab-check
	# Safety copy (design §9): the scripts root-owned outside the RavenOS folder, which the printer user can write
	lib=/usr/local/lib/ravenos-ab
	mkdir -p "$lib"
	for f in ravenos-ab.sh ravenos-ab-check.sh ravenos-ab-watchdog.sh ravenos-ab-policy.sh; do
		install -m 755 -o root -g root "$ravenos/scripts/$f" "$lib/$f"
	done
	ln -sfn "$lib/ravenos-ab.sh" /usr/local/sbin/ravenos-ab
	rm -f "$lib/source" # Q293's automatic refresh is gone: newer A/B scripts come with the System page's Install (§10b)
	changed=
	put_unit() { # $1 file, $2 body
		if [ "$(cat "$1" 2> /dev/null)" != "$2" ]; then printf '%s\n' "$2" > "$1"; changed=1; fi
	}
	put_unit /etc/systemd/system/ravenos-ab-copy.service "[Unit]
Description=RavenOS A/B safety copy (refreshed 3 hours after a change, only while idle)
After=moonraker.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/ravenos-ab tick"
	put_unit /etc/systemd/system/ravenos-ab-copy.timer "[Unit]
Description=RavenOS A/B safety copy, every 15 minutes

[Timer]
OnBootSec=5min
OnUnitInactiveSec=15min

[Install]
WantedBy=timers.target"
	# a system update that changes the boot files: the next restart becomes a trial (design §9.10). Not in a chroot.
	put_unit /etc/apt/apt.conf.d/80ravenos-ab 'DPkg::Post-Invoke { "if [ -d /run/systemd/system ] && [ -x /usr/local/sbin/ravenos-ab ]; then /usr/local/sbin/ravenos-ab arm || true; fi"; };'
	[ -z "$changed" ] || { systemctl daemon-reload; echo "A/B safety copy installed"; }
	systemctl enable -q --now ravenos-ab-copy.timer
	# Moonraker's System safety page: status, Copy now, Go back, Try again (no other arguments)
	sud=/etc/sudoers.d/032-ravenos-ab
	printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/ravenos-ab status, /usr/local/sbin/ravenos-ab copy now, /usr/local/sbin/ravenos-ab back, /usr/local/sbin/ravenos-ab again\n' "$user" > "$sud.new"
	chmod 440 "$sud.new"
	if visudo -cqf "$sud.new"; then mv "$sud.new" "$sud"; else rm -f "$sud.new"; echo "A/B: sudoers line rejected" >&2; fi
	# Q291 = 2: system packages update in place on A/B drives too (the A/B install had switched Mainsail's entry off)
	mc="$home/printer_data/config/moonraker.conf"
	if grep -qx 'enable_system_updates: False' "$mc" 2> /dev/null; then
		sed -i '/^enable_system_updates: False$/d' "$mc"
		echo "A/B: Mainsail's system updates switched on again (takes effect at Moonraker's next restart)"
	fi
	# both systems share the Pi's bootloader: no automatic bootloader updates, they could break both at once
	systemctl mask -q rpi-eeprom-update.service
	# Watchdogs (design-ab-upgrades.md §7a, Q258/Q259, 60 s): a side that can't start or freezes before systemd is
	# restarted, and the Pi goes back to the normal side. Kernel watchdog: this side's config.txt (the copy takes it along).
	if ravenos_kernel_watchdog /boot/firmware/config.txt; then
		echo "A/B: kernel watchdog 60 s (config.txt)"
	fi
fi

# Bootloader watchdog (design-ab-failover.md §2), EVERY install (Standard and A/B). Only the watchdog: the boot order
# stays the Pi's own (Q513). Once per Pi, on boards with a bootloader EEPROM (Pi 4, Pi 5); active after the next
# restart. A pieeprom.upd already in /boot/firmware is no reason to skip: --apply writes the newest installed bootloader
# with these settings over it (the 300 kept an unchanged pieeprom.upd from its image for good, which had blocked this,
# 2026-12-17). Printers installed before get it from the System page's Install (ravenos-parts.sh).
if command -v rpi-eeprom-config > /dev/null && vcgencmd bootloader_version > /dev/null 2>&1; then
	cur=$(rpi-eeprom-config 2> /dev/null || true)
	new=$(printf '%s\n' "$cur" | ravenos_eeprom_config)
	if [ -n "$cur" ] && [ -n "$new" ]; then
		eeprom=$(mktemp)
		printf '%s\n' "$new" > "$eeprom"
		if rpi-eeprom-config --apply "$eeprom" > /dev/null; then
			echo "Bootloader watchdog 60 s, active after the next restart"
		else
			echo "The bootloader settings couldn't be set (rpi-eeprom-config failed)" >&2
		fi
		rm -f "$eeprom"
	fi
fi

# Screen rotation (Q297 = 3): the RavenOS System page turns KlipperScreen through Moonraker. Root-owned copy outside
# the RavenOS folder (the printer user can write that), sudoers line with only these arguments.
if [ -e /etc/systemd/system/KlipperScreen.service ] || systemctl cat KlipperScreen > /dev/null 2>&1; then
	install -m 755 -o root -g root "$ravenos/scripts/ravenos-screen.sh" /usr/local/sbin/ravenos-screen
	sud=/etc/sudoers.d/033-ravenos-screen
	printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/ravenos-screen status, /usr/local/sbin/ravenos-screen rotate 0, /usr/local/sbin/ravenos-screen rotate 90, /usr/local/sbin/ravenos-screen rotate 180, /usr/local/sbin/ravenos-screen rotate 270\n' "$user" > "$sud.new"
	chmod 440 "$sud.new"
	if visudo -cqf "$sud.new"; then mv "$sud.new" "$sud"; else rm -f "$sud.new"; echo "screen: sudoers line rejected" >&2; fi
fi

# login logo (Q216): from profile.d, so only for the printer user in a terminal, never for the app's SSH commands
login=/etc/profile.d/ravenos-login.sh
want="# RavenOS logo at login (written by ravenos-system.sh)
case \$- in *i*)
	if [ \"\$(id -un)\" = \"$user\" ] && [ -t 1 ] && [ -z \"\$TMUX\$STY\" ] && [ -r \"$ravenos/scripts/ravenos-login.sh\" ]; then
		sh \"$ravenos/scripts/ravenos-login.sh\"
	fi ;;
esac"
if [ "$(cat "$login" 2> /dev/null)" != "$want" ]; then
	printf '%s\n' "$want" > "$login"
	echo "RavenOS logo at login"
fi
# Debian's own login text off; a text the user wrote stays
if grep -q 'programs included with the Debian GNU/Linux system' /etc/motd 2> /dev/null; then
	: > /etc/motd
fi
if [ -x /etc/update-motd.d/10-uname ]; then
	chmod -x /etc/update-motd.d/10-uname
fi

# New system parts after a RavenOS update (design-ab-upgrades.md §10b, Q382 = 2): the RavenOS System page compares the
# folder's parts with the ones noted here and offers "Install", which runs this script again. Root-owned copy, like the
# screen tool; the checksum is written last, so a run that stopped half-way still shows "Install".
plib=/usr/local/lib/ravenos
mkdir -p "$plib"
install -m 755 -o root -g root "$ravenos/scripts/ravenos-parts.sh" "$plib/ravenos-parts.sh"
ln -sfn "$plib/ravenos-parts.sh" /usr/local/sbin/ravenos-parts
printf '%s\n' "$ravenos" > "$plib/folder"
printf '%s\n' "$user" > "$plib/user"
sud=/etc/sudoers.d/034-ravenos-parts
printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/ravenos-parts status, /usr/local/sbin/ravenos-parts install\n' "$user" > "$sud.new"
chmod 440 "$sud.new"
if visudo -cqf "$sud.new"; then mv "$sud.new" "$sud"; else rm -f "$sud.new"; echo "system parts: sudoers line rejected" >&2; fi
# Q533: comment-only changes don't change this sum, so neither the System page nor the Configurator asks again for them
bash "$plib/ravenos-parts.sh" sum "$ravenos/scripts" > "$plib/parts-sum.new"
mv "$plib/parts-sum.new" "$plib/parts-sum"
exit 0

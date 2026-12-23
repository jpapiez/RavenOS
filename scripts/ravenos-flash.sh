#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS flasher, Pi side (T7, docs/design-t7-flasher.md in RavenOS-Configurator). Run as root by the app over SSH
# (sudo). The app makes a work folder (/tmp/ravenos-flash.XXXXXXXX) holding seed.config (and katapult.seed for CAN),
# then calls these in order. Klipper's own folder (~/klipper/.config, ~/klipper/out) is never touched: builds go to
# the work folder, so the running Klipper and the Pi's klipper_mcu stay as they are.
#
#   build <dir>                          olddefconfig + make into <dir>/out/ (checks the board's key lines survived)
#   flash-usb <dir> <serial> <role>      the board runs Klipper: Klipper's own "make flash" over its USB serial
#   flash-dfu <dir> <serial> <role>      the board is in DFU mode (STM32) or BOOT mode (RP2040)
#   build-katapult <dir>                 Katapult from <dir>/katapult.seed (CAN boards' bootloader)
#   dfu-katapult <dir> <address> <role>  DFU mode: Katapult at the start of flash, Klipper for CAN at <address>
#   boot-katapult <dir>                  BOOT mode (RP2040): Katapult for CAN; Klipper follows over the CAN cable
#   dfu-klipper <dir> <role>             DFU mode: Klipper for CAN only (boards keeping their own bootloader)
#   to-dfu <serial>                      the board runs Klipper on USB: sends it into DFU mode, no buttons
#   flash-bridge <dir> <role> dfu | usb <serial> | can <iface> <uuid>
#                                        main board as USB-to-CAN bridge: in DFU mode, running Klipper on USB, or already
#                                        the bridge. Puts Katapult on when it isn't there yet, then Klipper, over USB
#   can-query <iface>                    the nodes on the CAN bus (Katapult's flashtool -q)
#   can-flash <dir> <iface> <uuid> <role>  Klipper for CAN through Katapult, over the CAN cable
#   host-mcu <dir>                       rebuild the Pi's own klipper_mcu (Linux process) and restart it
#   clean <dir>                          remove the work folder
#
# Every flash refuses while a print runs or is paused, stops Klipper only for the flash and starts it again (also on
# errors), and after a good flash keeps the board's final .config as RavenOS/firmware/<role>.config (git-ignored), so
# a later Klipper update can rebuild the board without the app.
set -euo pipefail

die() { echo "ERROR: $*" >&2; exit 1; }
[ "$EUID" -eq 0 ] || die "Please run as root"

RAVENOS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USERNAME="$(stat -c %U "$RAVENOS_DIR")"
HOME_DIR="$(getent passwd "$USERNAME" | cut -d: -f6)"
KLIPPER_DIR="${KLIPPER_DIR:-$HOME_DIR/klipper}"
KATAPULT_DIR="${KATAPULT_DIR:-$HOME_DIR/katapult}"
PY="${KLIPPER_ENV:-$HOME_DIR/klippy-env}/bin/python"
FIRMWARE_DIR="$RAVENOS_DIR/firmware"
MOONRAKER="${MOONRAKER_URL:-http://127.0.0.1:7125}"
STM32_DFU="0483:df11"
RP2040_BOOT="2e8a:0003"

as_user() { sudo -u "$USERNAME" -- "$@"; }

dir_ok() {
	[[ "${1:-}" =~ ^/tmp/ravenos-flash\.[A-Za-z0-9]{6,}$ ]] || die "Bad work folder '${1:-}'"
	[ -d "$1" ] && [ "$(stat -c %U "$1")" = "$USERNAME" ] || die "Work folder $1 missing"
}
# our names (<board id>, -t0, -b2) are lower case; BTT's add-on boards keep theirs: vivid_<chip id in upper-case hex>
serial_ok() { [[ "${1:-}" =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$ ]] || die "Bad board serial '${1:-}'"; }
# mcu, or the name of an [mcu <name>] section: toolboard_t0…, mcu_b2…, add-on boards (ViViD…), never more than one MCU
role_ok() { [[ "${1:-}" =~ ^[a-z][a-z0-9_]{0,39}$ ]] || die "Bad board role '${1:-}'"; }
iface_name_ok() { [[ "${1:-}" =~ ^can[0-9]$ ]] || die "Bad CAN interface '${1:-}'"; }
iface_ok() {
	iface_name_ok "${1:-}"
	ip link show "$1" > /dev/null 2>&1 || die "There is no $1 on this Pi. Is the CAN adapter connected and set up?"
}
uuid_ok() { [[ "${1:-}" =~ ^[0-9a-f]{12}$ ]] || die "Bad CAN UUID '${1:-}'"; }

# Never while printing or paused. When Klipper isn't ready (e.g. it refuses an old board) there is no print to stop.
not_printing() {
	local st
	st="$(curl -s -m 5 "$MOONRAKER/printer/objects/query?print_stats=state" 2> /dev/null | grep -o '"state": *"[a-z]*"' | head -1 | sed 's/.*"\([a-z]*\)"$/\1/' || true)"
	case "$st" in printing | paused) die "The printer is $st. Flashing waits until the print is finished." ;; esac
}

klipper_was_running=0
stop_klipper() {
	if systemctl is-active --quiet klipper; then
		klipper_was_running=1
		echo "Stopping Klipper"
		systemctl stop klipper
	fi
}
start_klipper() {
	chown -R "$USERNAME:" "$KLIPPER_DIR" 2> /dev/null || true # make flash as root may build helper tools in there
	if [ "$klipper_was_running" -eq 1 ]; then
		echo "Starting Klipper"
		systemctl start klipper || true
	fi
}

BY_ID="${BY_ID:-/dev/serial/by-id}"
SYS="${SYS:-/sys}"
by_id() { find "$BY_ID" -maxdepth 1 -name "usb-*_${1}-if00" 2> /dev/null | head -1; }
count_usb() { lsusb 2> /dev/null | grep -c "$1" || true; }
mcu_of() { sed -n 's/^CONFIG_MCU="\(.*\)"$/\1/p' "$1/.config"; }

# The board is back under its own name (waits up to 20 s for it to restart).
wait_back() {
	local _
	for _ in $(seq 1 20); do
		[ -n "$(by_id "$1")" ] && return 0
		sleep 1
	done
	return 1
}

save_config() {
	install -d -o "$USERNAME" -g "$(id -gn "$USERNAME")" "$FIRMWARE_DIR"
	install -o "$USERNAME" -g "$(id -gn "$USERNAME")" -m 644 "$1/.config" "$FIRMWARE_DIR/$2.config"
	echo "Kept the build settings as RavenOS/firmware/$2.config"
}

ensure_katapult() {
	if [ ! -f "$KATAPULT_DIR/scripts/flashtool.py" ]; then
		echo "Fetching Katapult into $KATAPULT_DIR"
		as_user git clone --depth 1 https://github.com/Arksine/katapult "$KATAPULT_DIR"
	fi
}

# Writes a file in DFU mode and starts it. The board restarts before it answers dfu-util's last question ("Error during
# download get_status", SKRat 2026-12-10), so a complete download counts, not dfu-util's exit code.
dfu_start() {
	dfu-util -a 0 -d "$STM32_DFU" -s "$2:leave" -D "$3" 2>&1 | tee "$1/dfu.log" || true
	grep -q "File downloaded successfully" "$1/dfu.log" || die "The board didn't take the firmware (DFU)."
}

# RavenOS's first images set RestartSec for CAN. A Klipper USB-to-CAN bridge can't do that, and systemd-networkd then
# leaves can0 down. Takes the line out of our own file.
fix_can_network() {
	local f=/etc/systemd/network/25-can.network
	grep -qs '^RestartSec=' "$f" || return 0
	sed -i '/^RestartSec=/d' "$f"
	networkctl reload || true
	echo "CAN network: took out RestartSec, the USB-to-CAN bridge doesn't support it"
}

flashtool() { "$PY" "$KATAPULT_DIR/scripts/flashtool.py" "$@"; }

# <dir>/katapult.seed → <dir>/katapult/out/katapult.bin
make_katapult() {
	local dir="$1" want
	ensure_katapult
	as_user mkdir -p "$dir/katapult"
	as_user cp "$dir/katapult.seed" "$dir/katapult/.config"
	as_user make -s -C "$KATAPULT_DIR" KCONFIG_CONFIG="$dir/katapult/.config" OUT="$dir/katapult/out/" olddefconfig > /dev/null
	while IFS= read -r want; do
		[[ "$want" =~ ^CONFIG_.+=.+ ]] || continue
		grep -qxF "$want" "$dir/katapult/.config" || die "Katapult's build settings dropped '$want'"
	done < "$dir/katapult.seed"
	as_user make -s -C "$KATAPULT_DIR" KCONFIG_CONFIG="$dir/katapult/.config" OUT="$dir/katapult/out/" -j"$(nproc)" > /dev/null
	# an RP2040's is a .uf2; the "withclear" one also wipes the start of the old firmware, so it waits in Katapult
	[ -s "$dir/katapult/out/katapult.bin" ] || [ -s "$dir/katapult/out/katapult.withclear.uf2" ] || die "The Katapult build made no firmware file"
	echo "Built Katapult."
}

# Where Klipper starts in flash, from its final build settings ("0x08002000").
app_address() {
	local a
	a="$(sed -n 's/^CONFIG_FLASH_APPLICATION_ADDRESS=\(0x[0-9a-fA-F]*\)$/\1/p' "$1/.config")"
	[ -n "$a" ] || die "Klipper's build settings have no application address"
	printf '0x%08x' "$a"
}

# A bridge's Katapult talks USB and follows from Klipper's own build settings (chip, clock, start address), so an update
# can make it from RavenOS/firmware/<role>.config without the app.
bridge_katapult_seed() {
	local dir="$1" chip off
	chip="$(mcu_of "$dir" | sed -n 's/^\(stm32[a-z0-9]*\)xx$/\1/p' | tr '[:lower:]' '[:upper:]')"
	[ -n "$chip" ] || die "Katapult is only built for STM32 boards here, not for $(mcu_of "$dir")"
	off=$(($(app_address "$dir") - 0x08000000))
	[ "$off" -gt 0 ] || die "The saved build settings leave no room for Katapult. Flash this board once from the RavenOS Configurator (Board preparation)."
	{
		echo "CONFIG_LOW_LEVEL_OPTIONS=y"
		echo "CONFIG_MACH_STM32=y"
		echo "CONFIG_MACH_$chip=y"
		grep -E '^CONFIG_STM32_CLOCK_REF_[A-Z0-9]+=y$' "$dir/.config"
		echo "CONFIG_STM32_USB_PA11_PA12=y"
		printf 'CONFIG_STM32_APP_START_%X=y\n' "$off"
		echo "CONFIG_ENABLE_DOUBLE_RESET=y"
	} | as_user tee "$dir/katapult.seed" > /dev/null
}

# DFU mode: Katapult at the start of flash (replaces the maker's bootloader), Klipper at $2.
dfu_katapult_klipper() {
	echo "Flashing Katapult (DFU)"
	dfu-util -a 0 -d "$STM32_DFU" -s 0x08000000:mass-erase:force -D "$1/katapult/out/katapult.bin"
	echo "Flashing Klipper for CAN at $2 (DFU)"
	dfu_start "$1" "$2" "$1/out/klipper.bin"
}

katapult_usb() { find /dev/serial/by-id -maxdepth 1 -name 'usb-katapult_*-if00' 2> /dev/null | sort; }
# Boards waiting in Katapult (older ones call themselves CanBoot) by USB port: "1-1.4 stm32f429xx ttyACM0" per board.
katapult_ports() {
	local d tty
	for d in "$SYS"/bus/usb/devices/*; do
		[ "$(cat "$d/idVendor" 2> /dev/null):$(cat "$d/idProduct" 2> /dev/null)" = "1d50:6177" ] || continue
		tty="$(find "$d/" -maxdepth 3 -name 'ttyACM*' 2> /dev/null | head -1)"
		[ -z "$tty" ] || echo "${d##*/} $(cat "$d/product" 2> /dev/null) ${tty##*/}"
	done
}
usb_port() { basename "$(readlink -f "$SYS/class/tty/$(basename "$(readlink -f "$1")")/device/..")"; } # <serial device>
# The board in Katapult on this USB port, or, with port "", the only one waiting; always the same chip as the build.
katapult_dev() { # <dir> <port>
	local hits
	hits="$(katapult_ports | awk -v chip="$(mcu_of "$1")" -v port="$2" '(port == "" || $1 == port) && $2 == chip { print "/dev/" $3 }')"
	[ "$(grep -c . <<< "$hits")" -ne 1 ] || echo "$hits"
}
# Klipper through the Katapult already on the board; only when both agree where Klipper starts.
flash_katapult() { # <dir> <device>
	local start
	ensure_katapult
	start="$(flashtool -d "$2" -s | sed -n 's/^Application Start: *\(0x[0-9A-Fa-f]*\).*/\1/p')"
	[ -n "$start" ] || die "The board's bootloader didn't answer. Turn the printer's power off and on and try again."
	[ "$((start))" -eq "$(($(app_address "$1")))" ] || die "The bootloader on this board starts Klipper at $start, this firmware at $(app_address "$1"). Nothing was written. Turn the printer's power off and on."
	flashtool -d "$2" -f "$1/out/klipper.bin"
}
# The CAN UUID of a board waiting in Katapult on USB, from the chip id in its USB name (Katapult's own sum).
katapult_uuid() {
	# last line only: Katapult's function prints a debug line of its own first
	"$PY" - "$KATAPULT_DIR/scripts" "$1" <<- 'PY' 2> /dev/null | tail -1 || true
	import re, sys
	sys.path.insert(0, sys.argv[1])
	import flashtool
	print("%012x" % flashtool.convert_usbsn_to_uuid(re.search(r"_([0-9A-Fa-f]+)-if00$", sys.argv[2]).group(1)))
	PY
}
# The one board in Katapult on USB; with a UUID only that board.
find_katapult() {
	local d hits=()
	while IFS= read -r d; do
		[ -n "$d" ] || continue
		if [ -z "${1:-}" ] || [ "$(katapult_uuid "$d")" = "$1" ]; then hits+=("$d"); fi
	done < <(katapult_usb)
	[ "${#hits[@]}" -eq 1 ] && echo "${hits[0]}"
	return 0
}
# A Klipper USB-to-CAN bridge is on USB and its CAN interface is up.
bridge_up() {
	local n usb
	for n in /sys/class/net/can*; do
		[ -e "$n" ] || continue
		usb="$(readlink -f "$n/device/..")"
		grep -qsi '^klipper' "$usb/manufacturer" || continue
		ip link show "${n##*/}" | grep -q '[<,]UP[,>]' && return 0
	done
	return 1
}
wait_for() { # <seconds> <command…>
	local _ n="$1"
	shift
	for _ in $(seq 1 "$n"); do
		"$@" && return 0
		sleep 1
	done
	return 1
}
one_dfu() { [ "$(count_usb "$STM32_DFU")" -eq 1 ]; }
in_bootloader() { one_dfu || [ -n "$(find_katapult "${1:-}")" ]; }

# Klipper's build checks against the whole chip, not the space left beside the bootloader (32 KB chips: STM32F042).
size_ok() { # <dir>
	local size start base have room
	[ -s "$1/out/klipper.bin" ] || return 0
	size="$(sed -n 's/^CONFIG_FLASH_SIZE=//p' "$1/.config")"
	start="$(sed -n 's/^CONFIG_FLASH_APPLICATION_ADDRESS=//p' "$1/.config")"
	base="$(sed -n 's/^CONFIG_FLASH_BOOT_ADDRESS=//p' "$1/.config")"
	[ -n "$size" ] && [ -n "$start" ] && [ -n "$base" ] || return 0
	have="$(stat -c %s "$1/out/klipper.bin")"
	room=$((size - (start - base)))
	[ "$have" -le "$room" ] || die "The firmware is too big for this board: $have bytes, and $room fit beside its bootloader. Klipper features have to be left out in the board's build settings."
}

kmake() { make -s -C "$KLIPPER_DIR" KCONFIG_CONFIG="$1/.config" OUT="$1/out/" "${@:2}"; }

cmd="${1:-}"
case "$cmd" in
build)
	dir_ok "${2:-}"
	dir="$2"
	[ -s "$dir/seed.config" ] || die "No seed.config in $dir"
	as_user cp "$dir/seed.config" "$dir/.config"
	as_user make -s -C "$KLIPPER_DIR" KCONFIG_CONFIG="$dir/.config" OUT="$dir/out/" olddefconfig > /dev/null
	# The lines that make it this board must survive olddefconfig (a Kconfig rename would silently drop them):
	# chip choice (CONFIG_MCU is worked out from it; files can carry a stale one), USB serial, bootloader offset,
	# clock, and everything after a "# Raven 3D Tech:" line (what we added for CAN, an add-on board's USB pins and features).
	{
		grep -E '^CONFIG_(MACH_[A-Za-z0-9]+|USB_SERIAL_NUMBER|USB_SERIAL_NUMBER_CHIPID|STM32_FLASH_START_[0-9A-F]+|(RP2040|RPXXXX|LPC)_FLASH_START_[0-9A-F]+|STM32_CLOCK_REF_[A-Z0-9]+)=' "$dir/seed.config" || true
		sed -n '/^# Raven 3D Tech:/,$p' "$dir/seed.config" | grep -E '^CONFIG_.+=.+' || true
	} | while IFS= read -r want; do
		grep -qxF "$want" "$dir/.config" || die "Klipper's build settings dropped '$want'. This Klipper may be too new or too old for the board's build settings."
	done
	echo "Building Klipper for $(mcu_of "$dir")"
	as_user make -s -C "$KLIPPER_DIR" KCONFIG_CONFIG="$dir/.config" OUT="$dir/out/" -j"$(nproc)" > /dev/null
	[ -s "$dir/out/klipper.bin" ] || [ -s "$dir/out/klipper.uf2" ] || [ -s "$dir/out/klipper.elf.hex" ] || die "The build made no firmware file"
	size_ok "$dir"
	echo "Built."
	;;
flash-usb)
	dir_ok "${2:-}"; serial_ok "${3:-}"; role_ok "${4:-}"
	dir="$2"; serial="$3"; role="$4"
	[ -f "$dir/.config" ] || die "Build it first"
	not_printing
	dev="$(by_id "$serial")"
	kat=""; port=""
	if [ -n "$dev" ]; then port="$(usb_port "$dev")"; else kat="$(katapult_dev "$dir" "")"; fi # left there by a flash that was cut off
	[ -n "$dev$kat" ] || die "$serial isn't on the Pi's USB (no /dev/serial/by-id/usb-…_${serial}-if00). Is it connected and running Klipper?"
	dfu_before="$(count_usb "$STM32_DFU")"
	stop_klipper
	trap start_klipper EXIT
	if [ -n "$kat" ]; then
		echo "The board is waiting in its bootloader (Katapult): flashing it there"
		flash_katapult "$dir" "$kat"
		wait_back "$serial" || die "Flashing failed: $serial didn't come back."
	else
		echo "Flashing $serial at $dev"
		flash_rc=0
		kmake "$dir" FLASH_DEVICE="$dev" flash || flash_rc=$? # judged by the board coming back
		sleep 5
		# Klipper's flash tool can look before the board is back on USB and then misses its Katapult (2026-12-19, 300)
		[ -n "$(by_id "$serial")" ] || kat="$(katapult_dev "$dir" "$port")"
		if [ -n "$kat" ]; then
			echo "The board is in its bootloader (Katapult), which Klipper's flash tool missed: flashing it there"
			flash_katapult "$dir" "$kat"
			wait_back "$serial" || die "Flashing failed: $serial didn't come back."
		elif wait_back "$serial"; then
			[ "$flash_rc" -eq 0 ] || echo "Note: the flash tool reported an error at the very end, but the board restarted with the new firmware. That's normal for STM32 boards that leave DFU mode on their own."
		elif [ "$dfu_before" -eq 0 ] && [ "$(count_usb "$STM32_DFU")" -eq 1 ]; then
			echo "The board stayed in DFU mode; flashing it once more over DFU."
			kmake "$dir" FLASH_DEVICE="$STM32_DFU" flash || true
			sleep 5
			wait_back "$serial" || die "Flashing failed: $serial didn't come back."
		else
			die "Flashing failed: $serial didn't come back."
		fi
	fi
	save_config "$dir" "$role"
	echo "Flashing successful."
	;;
flash-dfu)
	dir_ok "${2:-}"; serial_ok "${3:-}"; role_ok "${4:-}"
	dir="$2"; serial="$3"; role="$4"
	[ -f "$dir/.config" ] || die "Build it first"
	not_printing
	if [ "$(mcu_of "$dir")" = "rp2040" ]; then dev="$RP2040_BOOT"; what="BOOT mode"; else dev="$STM32_DFU"; what="DFU mode"; fi
	n="$(count_usb "$dev")"
	[ "$n" -eq 1 ] || die "Expected one board in $what, found $n."
	stop_klipper
	trap start_klipper EXIT
	echo "Flashing the board in $what"
	kmake "$dir" FLASH_DEVICE="$dev" flash || true
	sleep 5
	wait_back "$serial" || die "Flashing failed: $serial didn't show up on the Pi's USB. Remove the BOOT jumper (if it has one) and press RESET, then check again."
	save_config "$dir" "$role"
	echo "Flashing successful."
	;;
build-katapult)
	dir_ok "${2:-}"
	dir="$2"
	[ -s "$dir/katapult.seed" ] || die "No katapult.seed in $dir"
	make_katapult "$dir"
	;;
boot-katapult)
	dir_ok "${2:-}"
	dir="$2"
	uf2="$dir/katapult/out/katapult.withclear.uf2"
	[ -s "$uf2" ] || die "Build Katapult for the RP2040 first"
	not_printing
	n="$(count_usb "$RP2040_BOOT")"
	[ "$n" -eq 1 ] || die "Expected one board in BOOT mode, found $n."
	as_user make -s -C "$KATAPULT_DIR/lib/rp2040_flash" rp2040_flash > /dev/null
	fix_can_network
	echo "Flashing Katapult (BOOT mode)"
	"$KATAPULT_DIR/lib/rp2040_flash/rp2040_flash" "$uf2" || die "The board didn't take Katapult. Put it in BOOT mode again and retry."
	no_boot() { [ "$(count_usb "$RP2040_BOOT")" -eq 0 ]; }
	wait_for 10 no_boot || die "The board stayed in BOOT mode: Katapult didn't start."
	echo "Katapult is on it."
	;;
dfu-katapult | dfu-klipper)
	dir_ok "${2:-}"
	dir="$2"
	if [ "$cmd" = dfu-katapult ]; then
		[[ "${3:-}" =~ ^0x080[0-9a-f]{5}$ ]] || die "Bad application address '${3:-}'"
		addr="$3"; role_ok "${4:-}"; role="$4"
		[ -s "$dir/katapult/out/katapult.bin" ] || die "Build Katapult first"
	else
		role_ok "${3:-}"; role="$3"
		addr="$(app_address "$dir")"
	fi
	[ -s "$dir/out/klipper.bin" ] || die "Build Klipper first"
	command -v dfu-util > /dev/null || die "dfu-util is not installed"
	not_printing
	n="$(count_usb "$STM32_DFU")"
	[ "$n" -eq 1 ] || die "Expected one board in DFU mode, found $n."
	stop_klipper
	trap start_klipper EXIT
	fix_can_network
	if [ "$cmd" = dfu-katapult ]; then
		dfu_katapult_klipper "$dir" "$addr"
	else
		echo "Flashing Klipper for CAN at $addr (DFU)"
		dfu_start "$dir" "$addr" "$dir/out/klipper.bin"
	fi
	save_config "$dir" "$role"
	echo "Flashing successful. The board now starts Klipper on CAN."
	;;
to-dfu)
	serial_ok "${2:-}"
	serial="$2"
	ensure_katapult
	not_printing
	dev="$(by_id "$serial")"
	[ -n "$dev" ] || die "$serial isn't on the Pi's USB. Is it connected and running Klipper?"
	[ "$(count_usb "$STM32_DFU")" -eq 0 ] || die "Another board is already in DFU mode. Restart it first."
	stop_klipper
	trap start_klipper EXIT
	echo "Sending $serial into DFU mode"
	flashtool -d "$dev" -r
	wait_for 15 one_dfu || die "$serial didn't go into DFU mode by itself. Turn its power off and on, then flash it with DFU mode (BOOT button or jumper)."
	;;
flash-bridge)
	dir_ok "${2:-}"; role_ok "${3:-}"
	dir="$2"; role="$3"; from="${4:-}"; uuid=""; kat=""
	case "$from" in
	dfu) ;;
	usb) serial_ok "${5:-}" ;;
	can) iface_name_ok "${5:-}"; uuid_ok "${6:-}"; uuid="$6" ;;
	*) die "flash-bridge: dfu, usb <serial> or can <iface> <uuid>" ;;
	esac
	[ -s "$dir/out/klipper.bin" ] || die "Build it first"
	grep -qx 'CONFIG_USBCANBUS=y' "$dir/.config" || die "These build settings aren't for a USB-to-CAN bridge"
	command -v dfu-util > /dev/null || die "dfu-util is not installed"
	not_printing
	addr="$(app_address "$dir")"
	# everything is built before the board is touched
	bridge_katapult_seed "$dir"
	make_katapult "$dir"
	n="$(count_usb "$STM32_DFU")"
	if [ "$from" = dfu ]; then
		[ "$n" -eq 1 ] || die "Expected one board in DFU mode, found $n."
	else
		[ "$n" -eq 0 ] || die "A board is already in DFU mode. If it's this one, flash it with DFU mode; if not, restart it first."
	fi
	if [ "$from" = usb ]; then
		dev="$(by_id "$5")"
		[ -n "$dev" ] || die "$5 isn't on the Pi's USB. Is it connected and running Klipper?"
		[ -z "$(katapult_usb)" ] || die "Another board is waiting in Katapult on USB. Turn its power off and on first."
	fi
	stop_klipper
	trap start_klipper EXIT
	fix_can_network
	if [ "$from" = can ]; then kat="$(find_katapult "$uuid")"; fi # still in Katapult from a flash that was cut off
	if [ "$from" != dfu ] && [ -z "$kat" ]; then
		echo "Asking the board for its bootloader"
		if [ "$from" = usb ]; then
			flashtool -d "$dev" -r
		else
			iface_ok "$5"
			flashtool -i "$5" -u "$uuid" -r
		fi
		wait_for 15 in_bootloader "$uuid" || die "The board didn't go into its bootloader. Turn its power off and on, then flash it with DFU mode (BOOT button or jumper)."
		kat="$(find_katapult "$uuid")"
	fi
	if [ -n "$kat" ]; then
		echo "Katapult is on it: flashing Klipper through Katapult"
		start="$(flashtool -d "$kat" -s | sed -n 's/^Application Start: *\(0x[0-9A-Fa-f]*\).*/\1/p')"
		[ -n "$start" ] || die "Katapult on the board didn't answer. Turn its power off and on and try again."
		[ "$((start))" -eq "$((addr))" ] || die "The Katapult on this board starts Klipper at $start, ours at $addr. Flash it once with DFU mode (BOOT button or jumper); that puts our Katapult on."
		flashtool -d "$kat" -f "$dir/out/klipper.bin"
	else
		echo "Katapult isn't on it yet: it goes on now"
		dfu_katapult_klipper "$dir" "$addr"
	fi
	wait_for 25 bridge_up || die "Flashed, but the board didn't come back as the USB-to-CAN bridge. Turn its power off and on, then check again."
	save_config "$dir" "$role"
	echo "Flashing successful. The board runs as the USB-to-CAN bridge, with Katapult."
	;;
can-query)
	iface_ok "${2:-}"
	ensure_katapult
	not_printing
	stop_klipper
	trap start_klipper EXIT
	flashtool -i "$2" -q || true
	;;
can-flash)
	dir_ok "${2:-}"; iface_ok "${3:-}"; uuid_ok "${4:-}"; role_ok "${5:-}"
	dir="$2"; iface="$3"; uuid="$4"; role="$5"
	[ -s "$dir/out/klipper.bin" ] || die "Build it first"
	if grep -qx 'CONFIG_USBCANBUS=y' "$dir/.config"; then die "This board is the USB-to-CAN bridge: it's flashed with flash-bridge"; fi
	ensure_katapult
	not_printing
	stop_klipper
	trap start_klipper EXIT
	echo "Flashing $uuid on $iface through Katapult"
	flashtool -i "$iface" -u "$uuid" -f "$dir/out/klipper.bin"
	sleep 3
	nodes="$(flashtool -i "$iface" -q 2>&1 || true)"
	# A node Klipper already knows answers only once Klipper talks to it; that's fine. One still in Katapult is not.
	if grep -qi "$uuid.*Application: Katapult" <<< "$nodes"; then die "$uuid stayed in Katapult: the new firmware didn't start."; fi
	save_config "$dir" "$role"
	echo "Flashing successful."
	;;
host-mcu)
	dir_ok "${2:-}"
	dir="$2"
	[ -x /usr/local/bin/klipper_mcu ] || die "klipper_mcu isn't installed on this Pi"
	not_printing
	as_user bash -c "printf 'CONFIG_MACH_LINUX=y\\n' > '$dir/.config'"
	as_user make -s -C "$KLIPPER_DIR" KCONFIG_CONFIG="$dir/.config" OUT="$dir/out/" olddefconfig > /dev/null
	echo "Building klipper_mcu"
	as_user make -s -C "$KLIPPER_DIR" KCONFIG_CONFIG="$dir/.config" OUT="$dir/out/" -j"$(nproc)" > /dev/null
	[ -s "$dir/out/klipper.elf" ] || die "The build made no klipper.elf"
	install -m 755 "$dir/out/klipper.elf" /usr/local/bin/klipper_mcu
	systemctl restart klipper_mcu || die "klipper_mcu didn't restart"
	echo "Rebuilt klipper_mcu."
	;;
clean)
	dir_ok "${2:-}"
	rm -rf -- "$2"
	;;
*)
	die "usage: $0 build|flash-usb|flash-dfu|build-katapult|boot-katapult|dfu-katapult|dfu-klipper|to-dfu|flash-bridge|can-query|can-flash|host-mcu|clean …"
	;;
esac

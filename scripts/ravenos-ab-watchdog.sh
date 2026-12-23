# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Sourced by ravenos-system.sh and ravenos-ab.sh (design-ab-upgrades.md §7a, Q259).
#
#   ravenos_kernel_watchdog <config.txt>
#     makes sure the file ends with "[all]" + kernel_watchdog_timeout=60: from the kernel's start until systemd takes over
#     (Raspberry Pi OS's systemd feeds it from there, RuntimeWatchdogSec=1min). Returns 0 when it changed the file,
#     1 when it was already right.

ravenos_kernel_watchdog() {
	local f=$1
	[ -s "$f" ] || return 1
	# right already: the last kernel_watchdog_timeout line is ours and comes after the last section header
	if [ "$(tail -n 1 "$f")" = "kernel_watchdog_timeout=60" ] && [ "$(grep -c '^kernel_watchdog_timeout=' "$f")" = 1 ]; then
		return 1
	fi
	sed -i '/^kernel_watchdog_timeout=/d; /^# RavenOS A\/B: watchdog/d' "$f"
	# drop our own "[all]" when it's the last line (left from a run before), so it doesn't pile up
	if [ "$(tail -n 1 "$f")" = "[all]" ]; then sed -i '$d' "$f"; fi
	[ -z "$(tail -c 1 "$f")" ] || echo >> "$f"
	printf '[all]\n# RavenOS A/B: watchdog until systemd takes over (Q259)\nkernel_watchdog_timeout=60\n' >> "$f"
	return 0
}

#   ravenos_eeprom_config
#     reads the bootloader settings on stdin, prints them with BOOT_WATCHDOG_TIMEOUT=60 on top when it's missing or
#     different (a start that hangs in the bootloader restarts by itself); prints nothing when it's already right.
#     The only bootloader setting RavenOS writes: the boot order and everything else stay the Pi's own
#     (design-ab-failover.md §2, Q513). Lines before the first [section] count for every Pi, so it goes at the very top.
ravenos_eeprom_config() {
	local cur want=BOOT_WATCHDOG_TIMEOUT=60
	cur=$(cat)
	! printf '%s\n' "$cur" | grep -qFx "$want" || return 0
	printf '%s\n' "$want"
	printf '%s\n' "$cur" | grep -v '^BOOT_WATCHDOG_TIMEOUT=' || true
}

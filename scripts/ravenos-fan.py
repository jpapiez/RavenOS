#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
"""Fan of an Argon case on a Pi 4 (ravenos-fan.service, set up by ravenos-system.sh when it finds the case).

The case has its own fan controller on the Pi's I2C pins: address 0x1a, one byte = speed in percent. It does nothing by
itself, so without this the fan stays off. The speed follows the processor temperature; it only goes down again once the Pi
is 4 degrees below the step, so it doesn't hunt. If the temperature can't be read, the fan runs at full speed.
"""
import fcntl
import os
import signal
import sys
import time

BUS, ADDRESS, I2C_SLAVE = "/dev/i2c-1", 0x1A, 0x0703
STEPS = ((65, 100), (60, 75), (55, 50), (30, 30))  # from this temperature (C): this speed (%); 30 C = practically always on (user, 2026-12-10)
COOLER = 4
STOPPED = 50  # left running when the service stops


def speed_for(temp, now):
    """The new speed for this temperature, given the speed it runs at now."""
    for start, speed in STEPS:
        if temp >= start or (now >= speed and temp > start - COOLER):
            return speed
    return 0


def temperature():
    with open("/sys/class/thermal/thermal_zone0/temp") as f:
        return int(f.read()) / 1000


def main():
    fd = os.open(BUS, os.O_RDWR)
    fcntl.ioctl(fd, I2C_SLAVE, ADDRESS)

    def stop(*_):
        os.write(fd, bytes([STOPPED]))
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    now, sent = 0, 0.0
    while True:
        try:
            temp = temperature()
            want = speed_for(temp, now)
        except (OSError, ValueError):
            temp, want = None, 100
        # sent again every minute, in case the controller missed one
        if want != now or time.monotonic() - sent > 60 or not sent:
            os.write(fd, bytes([want]))  # an error ends the program; systemd starts it again
            if want != now:
                print(f"{temp} C: fan {want} %", flush=True)
            now, sent = want, time.monotonic()
        time.sleep(5)


if __name__ == "__main__":
    main()

# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS VAOC camera settings (design-t8 §3.15, Q136/Q137): the camera's own picture settings, set by RavenOS.
#   - autofocus OFF (Q137 = 1, Q141 = 1): the picture is focused by the nozzle's Z height only. A camera that
#     refocuses by itself hunts (soft picture) and changes the picture scale between T0 and T1. No lens control: the
#     Rat Rig VAOC camera reports focus 0-1023 but its lens doesn't move (tested on the 500, 2026-12-08).
#   - sharpness: a fixed RavenOS default of 4 (Q136 = 3, then Q143 = remove the page control, 2026-12-09: the nozzle
#     is focused by Z per tool, design-t8 §3.17). The camera's own default (1) is too soft for the nozzle finder.
# The camera forgets both when it is unplugged or restarts, so they are set again when Klipper is ready and every
# time VAOC starts.
#
#   [raven_vaoc_camera]
#   device: /dev/RavenOS/vaoc-camera     the VAOC camera (udev link)
#   sharpness: 4                         1-7, RavenOS default 4
#
#   RAVEN_VAOC_CAMERA                    set autofocus off + sharpness
#
#   status: sharpness, autofocus (False once set), error ("" when the camera took the settings)
import logging
import subprocess

V4L2_CTL = 'v4l2-ctl'
MIN_SHARPNESS, MAX_SHARPNESS = 1, 7


class RavenVaocCamera:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.device = config.get('device', '/dev/RavenOS/vaoc-camera')
        self.sharpness = config.getint('sharpness', 4, minval=MIN_SHARPNESS, maxval=MAX_SHARPNESS)
        self.autofocus = None  # unknown until set
        self.error = ""
        self.printer.register_event_handler('klippy:ready', self._handle_ready)
        self.printer.lookup_object('gcode').register_command(
            'RAVEN_VAOC_CAMERA', self.cmd_RAVEN_VAOC_CAMERA,
            desc="VAOC camera: autofocus off + sharpness")

    def _apply(self, sharpness):
        cmd = [V4L2_CTL, '-d', self.device, '-c', 'focus_automatic_continuous=0', '-c', 'sharpness=%d' % sharpness]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            self.error = "VAOC camera: can't run v4l2-ctl (%s)" % e
            return False
        if res.returncode != 0:
            self.error = ("VAOC camera %s didn't take the settings: %s"
                          % (self.device, (res.stderr or res.stdout).strip() or 'exit %d' % res.returncode))
            return False
        self.autofocus, self.error = False, ""
        return True

    def _handle_ready(self):
        if not self._apply(self.sharpness):
            # the camera may be unplugged right now: VAOC start tries again
            logging.info(self.error)

    def cmd_RAVEN_VAOC_CAMERA(self, gcmd):
        if not self._apply(self.sharpness):
            raise gcmd.error(self.error + ". Is the VAOC camera plugged in?")
        gcmd.respond_info("VAOC camera: autofocus off, sharpness %d" % self.sharpness)

    def get_status(self, eventtime):
        return {'sharpness': self.sharpness, 'autofocus': self.autofocus, 'error': self.error}


def load_config(config):
    return RavenVaocCamera(config)

# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Sensorless homing of X or Y (macros/homing.cfg): all X and Y motors run on a low current and the printer on a low
# acceleration while the axis homes. Afterwards both go back, also when homing fails (a macro can't do that).
#
#   [raven_sensorless]       (no options)
#   RAVEN_SENSORLESS_HOME AXIS=X|Y CURRENT=<A> ACCEL=<mm/s²>
#
# CURRENT never goes above a motor's run_current. It goes back to the run_current from the config, not to what Klipper
# reports: that is rounded to the driver's steps and would creep down with every homing.
#
#   RAVEN_HOMING_MOVE [X=] [Y=] [Z=] SPEED=<mm/s>     for all printers: a move in machine coordinates while homing
# A normal G0 also goes through the bed mesh and skew correction: X then moves Z (or Y moves X) a little, and while that
# axis isn't homed yet Klipper stops with "Must home axis first".
import logging
import re

MOTOR = re.compile(r'tmc\d+ (stepper_[xy]\d*|dual_carriage)')
SETTLE = 0.3  # s after a change of current


class RavenSensorless:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.gcode.register_command('RAVEN_SENSORLESS_HOME', self.cmd_RAVEN_SENSORLESS_HOME,
                                    desc="Home X or Y without an endstop switch, on a low motor current")

        self.gcode.register_command('RAVEN_HOMING_MOVE', self.cmd_RAVEN_HOMING_MOVE,
                                    desc="Move in machine coordinates while homing: no bed mesh, skew or offsets")

    def cmd_RAVEN_HOMING_MOVE(self, gcmd):
        to = [gcmd.get_float(a, None) for a in 'XYZ']
        speed = gcmd.get_float('SPEED', above=0.)
        self.printer.lookup_object('toolhead').manual_move(to, speed)

    def _motors(self):
        cfg = self.printer.lookup_object('configfile').get_status(0)['settings']
        found = ((MOTOR.fullmatch(name), opts) for name, opts in cfg.items())
        return [(m.group(1), float(opts['run_current'])) for m, opts in found if m and 'run_current' in opts]

    def _restore(self, motors, accel):
        failed = []
        for cmd in ['SET_TMC_CURRENT STEPPER=%s CURRENT=%.3f' % m for m in motors] + ['SET_VELOCITY_LIMIT ACCEL=%.3f' % accel]:
            try:
                self.gcode.run_script_from_command(cmd)
            except self.printer.command_error as e:
                logging.exception("raven_sensorless: %s", cmd)
                failed.append(str(e))
        return failed

    def cmd_RAVEN_SENSORLESS_HOME(self, gcmd):
        axis = gcmd.get('AXIS').upper()
        if axis not in ('X', 'Y'):
            raise gcmd.error("RAVEN_SENSORLESS_HOME: AXIS must be X or Y")
        current = gcmd.get_float('CURRENT', above=0.)
        run = self.gcode.run_script_from_command
        toolhead = self.printer.lookup_object('toolhead')
        accel = toolhead.get_status(self.printer.get_reactor().monotonic())['max_accel']
        slow = min(accel, gcmd.get_float('ACCEL', above=0.))
        motors = self._motors()
        toolhead.wait_moves()
        homed = False
        try:
            for name, normal in motors:
                run('SET_TMC_CURRENT STEPPER=%s CURRENT=%.3f' % (name, min(current, normal)))
            run('SET_VELOCITY_LIMIT ACCEL=%.3f' % slow)
            toolhead.dwell(SETTLE)
            run('G28 %s' % axis)
            homed = True
        finally:
            # after a shutdown Klipper restarts with the config's values anyway
            failed = [] if self.printer.is_shutdown() else self._restore(motors, accel)
            if failed and not homed:
                gcmd.respond_info("The normal motor current may not be back, restart Klipper: %s" % failed[0])
        if failed:
            raise gcmd.error("The normal motor current isn't back after homing, restart Klipper: %s" % failed[0])
        toolhead.dwell(SETTLE)


def load_config(config):
    return RavenSensorless(config)

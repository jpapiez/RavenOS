# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS nozzle probe (T8 step C2, design-t8 §3.9): a switch the NOZZLE presses down on, e.g. the switch on the
# Rat Rig VAOC. It measures where each tool's nozzle tip sits in Z (T1's Z offset to T0, nozzle growth with heat).
# It is NOT the printer's [probe]: Z homing and the bed mesh keep using the real probe (Beacon). Built on mainline
# Klipper's own probe helpers (klippy/extras/probe.py).
#
#   [raven_nozzle_probe]
#   pin: ^PG10              switch pin
#   x_offset: 37.5          switch position from the VAOC camera centre (for the macros, not used here)
#   y_offset: 0
#   z_offset: -7            lowest Z the nozzle may go to while probing (safety floor, toolhead Z); FLOOR= may go
#                           deeper, at most MAX_EXTRA_DEPTH (3 mm) below it (Get Z-offset's "Search down to", Q135)
#   speed / lift_speed / samples / sample_retract_dist / samples_result / samples_tolerance /
#   samples_tolerance_retries   as mainline's [probe]
#   samples_drop: 0         samples thrown away first (settles the switch)
#
#   RAVEN_NOZZLE_PROBE [FLOOR=] [PROBE_SPEED=] [LIFT_SPEED=] [SAMPLES=] [SAMPLES_DROP=] [SAMPLE_RETRACT_DIST=]
#                      [SAMPLES_TOLERANCE=] [SAMPLES_TOLERANCE_RETRIES=] [SAMPLES_RESULT=median|average]
#                      [KEEP_GOING=1]
#       probes down from where the nozzle is; the trigger height (toolhead Z) goes to last_z_result.
#       The printer's Z limit ([stepper_z] position_min) is lowered to FLOOR for the probing move only.
#       KEEP_GOING=1: a failed probe doesn't stop the macro; the nozzle goes back up to where it started and the
#       reason lands in last_error (empty after a good probe), so the macro can take the tool out of the VAOC first.
#   QUERY_RAVEN_NOZZLE_PROBE   switch open / TRIGGERED
#
#   status: last_z_result, last_error, last_query, x_offset, y_offset, z_offset, max_extra_depth
from . import probe as kprobe
from . import manual_probe

MAX_EXTRA_DEPTH = 3.  # FLOOR= may go at most this far below z_offset


class _SwitchSession:
    """One hardware probe at a time, for mainline's SampleAveragingHelper."""
    def __init__(self, owner):
        self.owner = owner
        self.results = []

    def run_probe(self, gcmd):
        self.results.append(self.owner.descend(gcmd))

    def pull_probed_results(self):
        res, self.results = self.results, []
        return res

    def end_probe_session(self):
        self.results = []


class RavenNozzleProbe:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.x_offset = config.getfloat('x_offset', 0.)
        self.y_offset = config.getfloat('y_offset', 0.)
        self.z_floor = config.getfloat('z_offset')
        self.floor = self.z_floor  # this command's floor (FLOOR=)
        self.samples_drop = config.getint('samples_drop', 0, minval=0)
        self.param_helper = kprobe.ProbeParameterHelper(config)
        ppins = self.printer.lookup_object('pins')
        self.mcu_endstop = ppins.setup_pin('endstop', config.get('pin'))
        kprobe.LookupZSteppers(config, self.mcu_endstop.add_stepper)
        # listed as "vaoc" in QUERY_ENDSTOPS, so Mainsail's Endstops panel shows the switch (Q135)
        self.printer.load_object(config, 'query_endstops').register_endstop(
            self.mcu_endstop, 'vaoc')
        self.session = _SwitchSession(self)
        self.sampler = kprobe.SampleAveragingHelper(
            config, self.param_helper, self._start_session, nozzle_probe=True)
        self.last_z_result = 0.
        self.last_error = ""
        self.last_query = False
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('RAVEN_NOZZLE_PROBE', self.cmd_PROBE,
                               desc="Probe the nozzle on the nozzle switch (VAOC); result in last_z_result")
        gcode.register_command('QUERY_RAVEN_NOZZLE_PROBE', self.cmd_QUERY,
                               desc="Report the nozzle switch state")

    def _start_session(self, gcmd):
        self.session.results = []
        return self.session

    def _triggered(self):
        toolhead = self.printer.lookup_object('toolhead')
        return bool(self.mcu_endstop.query_endstop(toolhead.get_last_move_time()))

    def descend(self, gcmd):
        toolhead = self.printer.lookup_object('toolhead')
        pos = toolhead.get_position()
        if pos[2] <= self.floor:
            raise gcmd.error("Nozzle probe: the nozzle (Z %.3f) is already at the lowest probing height (Z %.3f)"
                             % (pos[2], self.floor))
        if self._triggered():
            raise gcmd.error("Nozzle probe: the switch is already pressed before moving"
                             " (nozzle sitting on it, or a wiring fault)")
        pos[2] = self.floor
        speed = self.param_helper.get_probe_params(gcmd)['probe_speed']
        phoming = self.printer.lookup_object('homing')
        # Klipper refuses moves below [stepper_z] position_min (-7 on a VAOC printer). The search may go deeper
        # (Q135), so the Z limit is lowered to the floor for this one move and put back right after.
        kin = toolhead.get_kinematics()
        old = list(kin.limits[2]) if hasattr(kin, 'limits') else None
        if old is not None and old[0] <= old[1] and self.floor < old[0]:
            kin.limits[2] = (self.floor, old[1])
        else:
            old = None
        try:
            epos = phoming.probing_move(self.mcu_endstop, pos, speed, check_movement=True)
        except self.printer.command_error as e:
            reason = str(e)
            if "No trigger" in reason:
                reason = ("Nozzle probe: no trigger down to Z %.3f. Is the nozzle over the switch?"
                          % self.floor)
            raise self.printer.command_error(reason)
        finally:
            if old is not None:
                kin.limits[2] = tuple(old)
        return manual_probe.create_probe_result(epos)

    def cmd_PROBE(self, gcmd):
        toolhead = self.printer.lookup_object('toolhead')
        curtime = self.printer.get_reactor().monotonic()
        if 'z' not in toolhead.get_status(curtime)['homed_axes']:
            raise gcmd.error("Nozzle probe: home Z first")
        self.floor = gcmd.get_float('FLOOR', self.z_floor,
                                    minval=self.z_floor - MAX_EXTRA_DEPTH)
        params = self.param_helper.get_probe_params(gcmd)
        drop = gcmd.get_int('SAMPLES_DROP', self.samples_drop, minval=0)
        keep_going = gcmd.get_int('KEEP_GOING', 0, minval=0, maxval=1)
        start = toolhead.get_position()
        xy = start[:2]
        self.last_error = ""
        try:
            epos = self._probe(gcmd, toolhead, params, drop, xy)
        except self.printer.command_error as e:
            if not keep_going:
                raise
            self.last_error = str(e)
            # back up to where it started (the Z limit is back to normal: never below position_min here)
            toolhead.manual_move(xy + [max(start[2], toolhead.get_position()[2])], params['lift_speed'])
            gcmd.respond_raw("!! %s" % self.last_error)
            return
        self.last_z_result = epos.bed_z
        # lift off the switch
        toolhead.manual_move(xy + [epos.bed_z + params['sample_retract_dist']], params['lift_speed'])
        gcmd.respond_info("Nozzle probe result: z=%.6f" % epos.bed_z)

    def _probe(self, gcmd, toolhead, params, drop, xy):
        self.sampler.start_probe_session(gcmd)
        try:
            for _ in range(drop):
                res = self.descend(gcmd)
                gcmd.respond_info("Nozzle probe: settling touch at z=%.6f (dropped)" % res.bed_z)
                toolhead.manual_move(xy + [res.bed_z + params['sample_retract_dist']], params['lift_speed'])
            self.sampler.run_probe(gcmd)
            epos = self.sampler.pull_probed_results()[0]
        finally:
            if self.sampler.hw_probe_session is not None:
                self.sampler.end_probe_session()
        return epos

    def cmd_QUERY(self, gcmd):
        self.last_query = self._triggered()
        gcmd.respond_info("Nozzle switch: %s" % ("TRIGGERED" if self.last_query else "open"))

    def get_status(self, eventtime):
        return {'last_z_result': self.last_z_result,
                'last_error': self.last_error,
                'last_query': self.last_query,
                'x_offset': self.x_offset,
                'y_offset': self.y_offset,
                'z_offset': self.z_floor,
                'max_extra_depth': MAX_EXTRA_DEPTH}


def load_config(config):
    return RavenNozzleProbe(config)

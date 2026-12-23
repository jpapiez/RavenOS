# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS around the probe (parity design §6a in RavenOS-Configurator). Our own code.
#
#   [raven_probe]
#   z_offset: 0        the user's saved Z offset for prints with the Beacon's nozzle touch; SAVE_CONFIG writes it
#
#   Z_OFFSET_APPLY_PROBE / _ENDSTOP   save only the user's own adjustment: nozzle growth, T1's offset and the true zero
#       correction (raven_true_zero.py) are left out.
#       With the nozzle touch at print start the Beacon's model is made anew for every print, so the offset is kept here
#       and added to each print (_RAVEN_SAVED_Z, macros/beacon.cfg). CLEAR=1 removes it.
#   Z_TILT_ADJUST, QUAD_GANTRY_LEVEL  home first when not homed; by nozzle touch with beacon_contact_z_tilt_adjust;
#       never with a point off the bed
#   BED_MESH_CALIBRATE                corner speed beacon_bed_mesh_scv while the Beacon scans
#   IDEX: levelling and mesh first switch to the tool with the probe (_RAVEN_PROBE_TOOL); single probing commands stop
#       when another tool is active: its nozzle would go into the bed, because the probe is parked
#   RAVEN_HEAT_SAFE MACRO=<name> [ARGS="…"]   run a macro; when it fails, lift the nozzle and switch the heaters off
#
#   status: z_offset
LEVEL = ('Z_TILT_ADJUST', 'QUAD_GANTRY_LEVEL')
SINGLE = ('PROBE', 'PROBE_ACCURACY', 'PROBE_CALIBRATE', 'BEACON_CALIBRATE', 'BEACON_AUTO_CALIBRATE', 'BEACON_POKE',
          'BEACON_OFFSET_COMPARE', 'BEACON_ESTIMATE_BACKLASH', 'SCREWS_TILT_CALCULATE')
BED_EDGE = 2.  # mm: the nozzle stays this far inside the bed's edge when levelling by touch


class RavenProbe:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.name = config.get_name()
        self.z_offset = config.getfloat('z_offset', 0.)
        self.gcode.register_command('RAVEN_HEAT_SAFE', self.cmd_HEAT_SAFE,
                                    desc="Run MACRO; when it fails: nozzle up, heaters off (internal)")
        # "ready", not "connect": outside the dock probe's and the Beacon's own versions of these commands
        self.printer.register_event_handler('klippy:ready', self._ready)

    def _ready(self):
        self.beacon = self.printer.lookup_object('beacon', None)
        self.idex = self.printer.lookup_object('dual_carriage', None)
        for name in ('Z_OFFSET_APPLY_PROBE', 'Z_OFFSET_APPLY_ENDSTOP'):
            self._wrap(name, self._run_save)
        for name in LEVEL:
            self._wrap(name, self._run_level)
        self._wrap('BED_MESH_CALIBRATE', self._run_mesh)
        if self.idex is not None:
            for name in SINGLE:
                self._wrap(name, self._run_single)

    def _wrap(self, name, runner):
        desc = self.gcode.get_command_help().get(name)
        orig = self.gcode.register_command(name, None)
        if orig is not None:
            self.gcode.register_command(name, lambda gcmd: runner(orig, gcmd), desc=desc)

    def _now(self):
        return self.printer.get_reactor().monotonic()

    def _macro(self, name):
        m = self.printer.lookup_object('gcode_macro ' + name, None)
        return m.get_status(0.) if m is not None else {}

    def _on(self, name):
        return str(self._macro('RavenOS').get(name, False)).lower() == 'true'

    # ---- the user's saved Z offset
    def _not_the_users(self):
        # what our macros added to the G-code Z offset: T1's offset, nozzle growth, the saved offset itself
        tool = self._macro('_RAVEN_IDEX').get('applied', (0., 0., 0.))[2]
        tz = self.printer.lookup_object('raven_true_zero', None)
        return (float(tool) + float(self._macro('_RAVEN_NOZZLE_GROWTH').get('applied', 0.))
                + float(self._macro('_RAVEN_SAVED_Z').get('applied', 0.))
                + (float(tz.get_status(0.)['correction']) if tz is not None else 0.))

    def _run_save(self, orig, gcmd):
        gcode_move = self.printer.lookup_object('gcode_move')
        ours = self._not_the_users()
        touch = (self.beacon is not None and gcmd.get_command() == 'Z_OFFSET_APPLY_PROBE'
                 and self._on('beacon_contact_start_print_true_zero'))
        if not touch:
            total = gcode_move.homing_position[2]
            own = total - ours
            gcode_move.homing_position[2] = own if abs(own) > .000005 else 0.
            try:
                orig(gcmd)
            finally:
                gcode_move.homing_position[2] = total
            return
        if gcmd.get('CLEAR', '0').lower() in ('1', 'true', 'yes'):
            new = 0.
        else:
            own = gcode_move.homing_position[2] - ours
            if abs(own) < .000005:
                gcmd.respond_info("Nothing to save: you didn't change the Z offset (saved: %.3f mm)" % self.z_offset)
                return
            new = self.z_offset + own
        self.printer.lookup_object('configfile').set(self.name, 'z_offset', "%.5f" % new)
        gcmd.respond_info("Z offset for every print: %.3f mm (was %.3f mm).\nSAVE_CONFIG keeps it and restarts Klipper."
                          % (new, self.z_offset))

    # ---- levelling and mesh
    def _run_level(self, orig, gcmd):
        if 'xyz' not in self.printer.lookup_object('toolhead').get_status(self._now())['homed_axes']:
            # never "home first": home, then carry on (Q690)
            self.gcode.run_script_from_command('G28\n_RAVEN_Z_HOMED')
        params = dict(gcmd.get_command_parameters())
        if self.beacon is not None:
            chosen = any(k in params for k in ('PROBE_METHOD', 'PROBE', 'METHOD'))
            if not chosen and self._on('beacon_contact_z_tilt_adjust'):
                params['PROBE_METHOD'] = 'contact'
                params.setdefault('SAMPLES', str(int(self._macro('RavenOS').get('beacon_contact_z_tilt_adjust_samples', 2))))
                line = gcmd.get_command() + ''.join(' %s=%s' % kv for kv in params.items())
                gcmd = self.gcode.create_gcode_command(gcmd.get_command(), line, params)
            if params.get('PROBE_METHOD', '').lower() == 'contact':
                self._check_points(gcmd)
        self._with_probe_tool(orig, gcmd)

    def _check_points(self, gcmd):
        name = {'Z_TILT_ADJUST': 'z_tilt', 'QUAD_GANTRY_LEVEL': 'quad_gantry_level'}[gcmd.get_command()]
        helper = getattr(self.printer.lookup_object(name, None), 'probe_helper', None)
        if helper is None:
            raise gcmd.error("Levelling by nozzle touch: [%s]'s points can't be read" % name)
        size = self._macro('RavenOS').get('bed_size', (0, 0))
        if min(size) > 0:
            lo, hi = (BED_EDGE, BED_EDGE), (size[0] - BED_EDGE, size[1] - BED_EDGE)
        else:
            mesh = self.printer.lookup_object('configfile').get_status(self._now())['settings'].get('bed_mesh')
            if not mesh or 'mesh_min' not in mesh:
                raise gcmd.error("Levelling by nozzle touch needs the bed's size: set variable_bed_size: [x, y] under "
                                 "[gcode_macro RavenOS]")
            lo, hi = mesh['mesh_min'], mesh['mesh_max']
        for x, y in helper.probe_points:
            if not (lo[0] <= x <= hi[0] and lo[1] <= y <= hi[1]):
                raise gcmd.error(
                    "Levelling by nozzle touch: at the [%s] point %.0f, %.0f the nozzle isn't safely over the bed "
                    "(X %.0f to %.0f, Y %.0f to %.0f). Change the point, or set variable_beacon_contact_z_tilt_adjust: False"
                    % (name, x, y, lo[0], hi[0], lo[1], hi[1]))

    def _run_mesh(self, orig, gcmd):
        scv = float(self._macro('RavenOS').get('beacon_bed_mesh_scv', 0))
        scan = (self.beacon is not None and scv > 0 and gcmd.get('PROBE_METHOD', 'proximity').lower() == 'proximity'
                and gcmd.get('METHOD', 'beacon').lower() == 'beacon')
        if not scan:
            return self._with_probe_tool(orig, gcmd)
        old = self.printer.lookup_object('toolhead').get_status(self._now())['square_corner_velocity']
        self.gcode.run_script_from_command('SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=%.3f' % scv)
        try:
            self._with_probe_tool(orig, gcmd)
        finally:
            self.gcode.run_script_from_command('SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=%.3f' % old)

    # ---- IDEX: only the tool with the probe may probe
    def _with_probe_tool(self, orig, gcmd):
        if self.idex is None:
            return orig(gcmd)
        self.gcode.run_script_from_command('_RAVEN_PROBE_TOOL')
        orig(gcmd)
        self.gcode.run_script_from_command('_RAVEN_PROBE_TOOL BACK=1')

    def _run_single(self, orig, gcmd):
        st = self.idex.get_status(self._now())
        dt = int(self._macro('RavenOS').get('default_toolhead', 0))
        if st['carriage_%d' % dt] != 'PRIMARY' or st['carriage_%d' % (1 - dt)] != 'INACTIVE':
            raise gcmd.error("%s: the probe is on T%d. Switch to it first (IDEX_SINGLE, then T%d)" % (gcmd.get_command(), dt, dt))
        orig(gcmd)

    # ---- heaters off when a calibration fails
    def cmd_HEAT_SAFE(self, gcmd):
        try:
            self.gcode.run_script_from_command(('%s %s' % (gcmd.get('MACRO'), gcmd.get('ARGS', ''))).strip())
        except self.printer.command_error:
            if not self.printer.is_shutdown():
                # the chamber heater's relay too (a calibration with CHAMBER_TEMP), not only Klipper's heaters
                self.gcode.run_script_from_command('_RAVEN_CHAMBER_OFF\nTURN_OFF_HEATERS\n_RAVEN_LED STATUS=error')
                toolhead = self.printer.lookup_object('toolhead')
                v = self._macro('RavenOS')
                hop = float(v.get('homing_z_hop', 15.))
                if 'z' in toolhead.get_status(self._now())['homed_axes'] and toolhead.get_position()[2] < hop:
                    toolhead.manual_move([None, None, hop], float(v.get('macro_z_speed', 15.)))
            raise

    def get_status(self, eventtime):
        return {'z_offset': self.z_offset}


def load_config(config):
    return RavenProbe(config)

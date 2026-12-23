# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS dock probe: a probe the toolhead fetches from a dock and puts back (Klicky, Unklicky, Euclid). Our own code;
# design: docs/design-dock-probes.md in RavenOS-Configurator.
# The probe itself is Klipper's own [probe]; its switch reads TRIGGERED while the probe isn't on the toolhead.
#
#   [raven_dock_probe]      (no options; written by the Configurator for these probes)
#
# The dock is the user's, entered in printer.cfg under [gcode_macro RavenOS]:
#   variable_stowable_probe_position_preflight / _side / _dock / _exit
# Fetch: preflight, side, dock, exit, preflight. Put back: preflight, exit, dock, side, preflight.
#
#   DEPLOY_PROBE / STOW_PROBE       by hand. Stops when the probe isn't where it should be, before and after
#   Z tilt, quad gantry level, mesh, bed screws: fetch, run, put back. PROBE_CALIBRATE: put back before the paper test.
#   PROBE_ACCURACY: uses a probe fetched by hand, else fetches it. PROBE: only with the probe on.
#   _RAVEN_LEVEL_AND_MESH (START_PRINT): fetched once for everything in it, put back at its end.
#   _RAVEN_DOCK_CHECK / _FETCH / _RETURN   homing (macros/homing.cfg)
#
# Klipper's own activate_gcode can't do this: it must not move the toolhead.
#
#   status: ready (all four positions entered)
SPOTS = ('preflight', 'side', 'dock', 'exit')
SECTION = 'gcode_macro RavenOS'
VAR = 'stowable_probe_position_'
WRAPPED = ('Z_TILT_ADJUST', 'QUAD_GANTRY_LEVEL', 'BED_MESH_CALIBRATE', 'SCREWS_TILT_CALCULATE')
SESSION = '_RAVEN_LEVEL_AND_MESH'


class RavenDockProbe:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.in_session = False  # inside _RAVEN_LEVEL_AND_MESH
        self.held = False        # fetched by this session
        for name, func, desc in (
                ('DEPLOY_PROBE', self.cmd_DEPLOY, "Fetch the probe from its dock"),
                ('STOW_PROBE', self.cmd_STOW, "Put the probe back in its dock"),
                ('_RAVEN_DOCK_CHECK', self.cmd_CHECK, "Homing Z can start: dock known, probe in it (internal)"),
                ('_RAVEN_DOCK_FETCH', self.cmd_FETCH, "Homing: fetch the probe (internal)"),
                ('_RAVEN_DOCK_RETURN', self.cmd_RETURN, "Homing: put the probe back (internal)")):
            self.gcode.register_command(name, func, desc=desc)
        self.printer.register_event_handler('klippy:connect', self._connect)

    # Commands this printer has (also from sections the user added): run them with the probe on
    def _connect(self):
        if self.printer.lookup_object('probe', None) is None:
            raise self.printer.config_error("[raven_dock_probe] needs a [probe] section")
        for name in WRAPPED:
            self._wrap(name, self._run_with_probe)
        self._wrap('PROBE_CALIBRATE', self._run_calibrate)
        self._wrap('PROBE_ACCURACY', self._run_accuracy)
        self._wrap('PROBE', self._run_probe)
        self._wrap(SESSION, self._run_session)

    def _wrap(self, name, runner):
        desc = self.gcode.get_command_help().get(name)
        orig = self.gcode.register_command(name, None)
        if orig is None:
            return
        self.gcode.register_command(name, lambda gcmd: runner(orig, gcmd), desc=desc)

    # The dock
    def _choices(self):
        return self.printer.lookup_object(SECTION).get_status(0.)

    def _spots(self):
        v = self._choices()
        out = {}
        missing = []
        for s in SPOTS:
            p = v.get(VAR + s)
            try:
                x, y = p
                out[s] = (float(x), float(y))
            except (TypeError, ValueError):
                missing.append('variable_' + VAR + s)
        return out, missing

    def _need_spots(self):
        spots, missing = self._spots()
        if missing:
            raise self.gcode.error(
                "The probe's dock position isn't entered yet. In printer.cfg, under [gcode_macro RavenOS], fill in:\n"
                "%s\nG28 X Y works without it, so you can drive to the dock and read the positions." % "\n".join(missing))
        return spots

    def _attached(self):
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.wait_moves()
        toolhead.dwell(.1)
        self.gcode.run_script_from_command('QUERY_PROBE')
        now = self.printer.get_reactor().monotonic()
        return not self.printer.lookup_object('probe').get_status(now)['last_query']

    def _need_in_dock(self):
        if self._attached():
            raise self.gcode.error("The probe is already on the toolhead. Put it back in its dock by hand, then try again.")

    def _drive(self, spots, names):
        v = self._choices()
        toolhead = self.printer.lookup_object('toolhead')
        now = self.printer.get_reactor().monotonic()
        homed = toolhead.get_status(now)['homed_axes']
        if 'x' not in homed or 'y' not in homed:
            # never "home first": X and Y home on their own (user 2026-12-14)
            self.gcode.run_script_from_command('G28 X Y')
        self._lift(v)
        for n in names:
            toolhead.manual_move(list(spots[n]), float(v['macro_travel_speed']))

    def _lift(self, v):
        toolhead = self.printer.lookup_object('toolhead')
        now = self.printer.get_reactor().monotonic()
        hop = float(v['homing_z_hop'])
        # Z not homed yet: homing has lifted already
        if 'z' in toolhead.get_status(now)['homed_axes'] and toolhead.get_position()[2] < hop:
            toolhead.manual_move([None, None, hop], float(v['macro_z_speed']))

    def fetch(self):
        spots = self._need_spots()
        self._need_in_dock()
        self._drive(spots, ('preflight', 'side', 'dock', 'exit', 'preflight'))
        if not self._attached():
            raise self.gcode.error("The probe wasn't picked up from its dock. Check the dock position and the probe's wire.")

    def put_back(self):
        spots = self._need_spots()
        if not self._attached():
            raise self.gcode.error("The probe isn't on the toolhead, so it can't be put back. Look for it before you go on.")
        self._drive(spots, ('preflight', 'exit', 'dock', 'side', 'preflight'))
        if self._attached():
            raise self.gcode.error("The probe is still on the toolhead after putting it back. Put it in its dock by hand.")

    # With the probe on; in a session it stays on for the next step
    def _take(self):
        if not self.held:
            self.fetch()
            self.held = self.in_session

    def _give(self):
        if not self.in_session:
            self.put_back()

    def _guard(self, orig, gcmd):
        try:
            orig(gcmd)
        except self.gcode.error as e:
            raise self.gcode.error("%s\nThe probe wasn't put back: check it, then STOW_PROBE or put it in its dock by hand." % (e,))

    def _run_with_probe(self, orig, gcmd):
        if gcmd.get('METHOD', 'automatic').lower() == 'manual':
            return orig(gcmd)
        self._take()
        self._guard(orig, gcmd)
        self._give()

    def _run_session(self, orig, gcmd):
        self.in_session, self.held = True, False
        try:
            orig(gcmd)
            held = self.held
        finally:
            # after an error the probe counts as left behind: the next homing stops and says so (Q239)
            self.in_session = self.held = False
        if held:
            self.put_back()

    def _run_accuracy(self, orig, gcmd):
        if self._attached():
            return orig(gcmd)
        toolhead = self.printer.lookup_object('toolhead')
        start = toolhead.get_position()
        self.fetch()
        self._back_to(start)
        self._guard(orig, gcmd)
        self.put_back()

    def _run_probe(self, orig, gcmd):
        if not self._attached():
            raise gcmd.error("The probe isn't on the toolhead: run DEPLOY_PROBE first")
        orig(gcmd)

    def _run_calibrate(self, orig, gcmd):
        toolhead = self.printer.lookup_object('toolhead')
        now = self.printer.get_reactor().monotonic()
        if toolhead.get_status(now)['homed_axes'] != 'xyz':
            self.gcode.run_script_from_command('G28')
        self.fetch()
        # probe at the bed centre, then the paper test there with the bare nozzle
        self.gcode.run_script_from_command('_RAVEN_SAFE_Z_HOME')
        self._guard(orig, gcmd)
        paper = toolhead.get_position()
        self.put_back()
        self._back_to(paper)

    def _back_to(self, pos):
        v = self._choices()
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.manual_move([pos[0], pos[1]], float(v['macro_travel_speed']))
        toolhead.manual_move([None, None, pos[2]], float(v['macro_z_speed']))

    def cmd_DEPLOY(self, gcmd):
        self.fetch()

    def cmd_STOW(self, gcmd):
        self.put_back()

    def cmd_CHECK(self, gcmd):
        self._need_spots()
        if not self.held:
            self._need_in_dock()

    def cmd_FETCH(self, gcmd):
        self._take()

    def cmd_RETURN(self, gcmd):
        self._give()

    def get_status(self, eventtime):
        return {'ready': not self._spots()[1]}


def load_config(config):
    return RavenDockProbe(config)

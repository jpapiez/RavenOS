# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Beacon true zero correction (docs/design-true-zero-correction.md in RavenOS-Configurator). Multi-point true zero,
# our own code (Q264-Q266).
#
# After the nozzle touch that sets Z 0 (BEACON_AUTO_CALIBRATE), a few more single touches at random spots right next to
# it; touches that look wrong are thrown away and replaced; the mean of the lowest values corrects Z 0. One unlucky touch
# on a textured sheet no longer decides the first layer.
#
#   [raven_true_zero]                      in ravenos.cfg; turned off in printer.cfg with  [raven_true_zero]  disabled: True
#   disabled: False
#   z_rejection_threshold: 0.075           mm: higher touches are thrown away (the Beacon felt contact too early)
#   low_z_rejection_threshold: -0.15       mm: lower touches are thrown away (protects the bed)
#   max_retries: 10                        new spots allowed for thrown-away touches
#   sampling_strategy: 1                   1 = 7 values, 2 = 11, 3 = 13 (the first touch counts as one, value 0)
#   use_error_corrected_probing: False     3 touches per spot (diagnostics only)
#
#   BEACON_AUTO_CALIBRATE ... [SKIP_MULTIPOINT_PROBING=1]   the old correction always comes out first
#   The correction is its own part of the G-code Z offset (Q266): it stays through SAVE/RESTORE_GCODE_STATE, comes out
#   when Z is homed or the next touch starts, and Z_OFFSET_APPLY_PROBE leaves it out (raven_probe.py).
#
#   status: correction (mm, the part in the Z offset now), touches, thrown_away, margin (mm the touch spot needs from the
#           edge of the touch area), disabled
import math
import random

KEEP = 3            # the lowest values that are averaged
MIN_SPAN = 9.       # mm, smallest side of the square the spots are in
SAFETY = -0.2       # mm, a lower correction stops: not expected, protects the bed
TAKE = (7, 11, 13)  # values per sampling strategy, the first touch included


class TrueZeroError(Exception):
    pass


def tip_diameter(nozzle):
    """Width of the nozzle's flat tip: x1.5 below 0.25 mm, x2.5 up to 0.8 mm, else +1.35 mm."""
    if nozzle < .25:
        return 1.5 * nozzle
    if nozzle <= .8:
        return 2.5 * nozzle
    return nozzle + 1.35


def span(tip, count):
    """Side of the square: at least MIN_SPAN, and its area 4x the tips of all the spots that may be touched."""
    return max(MIN_SPAN, math.sqrt(math.pi * (tip / 2.) ** 2 * count * 4.))


def spots(count, centre, half, apart, rnd, tries=1000):
    """count random spots in the square centre +- half, each at least 'apart' from the others and from the centre."""
    out = []
    for _ in range(tries):
        if len(out) == count:
            break
        p = (rnd.uniform(centre[0] - half, centre[0] + half), rnd.uniform(centre[1] - half, centre[1] + half))
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) >= apart for q in [tuple(centre)] + out):
            out.append(p)
    if len(out) < count:
        raise TrueZeroError("couldn't place %d touch spots %.2f mm apart in a %.1f mm square" % (count, apart, 2 * half))
    return out


def correction(samples, keep=KEEP):
    """Mean of the lowest 'keep' values."""
    low = sorted(samples)[:keep]
    return sum(low) / len(low)


def fits(area, centre, half):
    """Is the square centre +- half inside area: ('rect', lo, hi) or ('round', origin, radius)."""
    if area is None:
        return True
    if area[0] == 'rect':
        lo, hi = area[1], area[2]
        return all(lo[k] <= centre[k] - half and centre[k] + half <= hi[k] for k in (0, 1))
    ox, oy = area[1]
    return all(math.hypot(centre[0] + sx * half - ox, centre[1] + sy * half - oy) <= area[2]
               for sx in (-1, 1) for sy in (-1, 1))


class Session:
    """One correction run. probe(x, y) touches and returns the height; returns (correction, touches, thrown away)."""

    def __init__(self, take, max_retries, high, low, probe):
        self.take, self.max_retries, self.high, self.low, self.probe = take, max_retries, high, low, probe

    def count(self):
        return self.take - 1 + self.max_retries

    def run(self, points):
        samples, thrown = [0.], []
        for x, y in points:
            if len(samples) == self.take:
                break
            z = self.probe(x, y)
            if self.low < z < self.high:
                samples.append(z)
            else:
                thrown.append(z)
        if len(samples) < self.take:
            raise TrueZeroError("%d of %d touches looked wrong (%s mm), more than the %d new spots allowed"
                                % (len(thrown), len(thrown) + len(samples) - 1,
                                   ', '.join('%.3f' % z for z in thrown), self.max_retries))
        return correction(samples), len(samples) + len(thrown), thrown


# ------------------------------------------------------------------------------------------------ Klipper module
class RavenTrueZero:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.disabled = config.getboolean('disabled', False)
        self.high = config.getfloat('z_rejection_threshold', .075, minval=.03)
        self.low = config.getfloat('low_z_rejection_threshold', -.15, maxval=0.)
        self.max_retries = config.getint('max_retries', 10, minval=0, maxval=15)
        self.take = TAKE[config.getint('sampling_strategy', 1, minval=1, maxval=3) - 1]
        self.careful = config.getboolean('use_error_corrected_probing', False)
        self.applied = 0.
        self.touches, self.thrown = 0, 0
        self.margin = 0.
        self.saved = {}
        self.area = None
        self.has_beacon = config.has_section('beacon')
        if not self.has_beacon:
            return
        if config.has_section('bed_mesh'):
            mesh = config.getsection('bed_mesh')
            radius = mesh.getfloat('mesh_radius', None, note_valid=False)
            if radius is not None:
                self.area = ('round', mesh.getfloatlist('mesh_origin', (0., 0.), count=2, note_valid=False), radius)
            else:
                lo = mesh.getfloatlist('mesh_min', count=2, note_valid=False)
                hi = mesh.getfloatlist('mesh_max', count=2, note_valid=False)
                lo, hi = [min(lo[k], hi[k]) for k in (0, 1)], [max(lo[k], hi[k]) for k in (0, 1)]
                beacon = config.getsection('beacon')
                c_lo = beacon.getfloatlist('contact_mesh_min', None, count=2, note_valid=False)
                c_hi = beacon.getfloatlist('contact_mesh_max', None, count=2, note_valid=False)
                if c_lo is not None:
                    lo = [max(lo[k], c_lo[k]) for k in (0, 1)]
                if c_hi is not None:
                    hi = [min(hi[k], c_hi[k]) for k in (0, 1)]
                self.area = ('rect', lo, hi)
        # mainline sends home_axes after every homing (Z by probe too, which has no home_rails_end); older ones only that
        self.printer.register_event_handler('homing:home_axes', self._homed)
        self.printer.register_event_handler('homing:home_rails_end', self._homed)
        # after raven_probe's IDEX wrapper ("ready", loaded before us), so ours is the outer one
        self.printer.register_event_handler('klippy:ready', self._ready)

    def _now(self):
        return self.printer.get_reactor().monotonic()

    def _settings(self):
        m = self.printer.lookup_object('gcode_macro RavenOS', None)
        return m.get_status(0.) if m is not None else {}

    def _nozzle(self):
        """The nozzle of the tool with the probe (IDEX: the default tool)."""
        name = 'extruder'
        if self.printer.lookup_object('dual_carriage', None) is not None and int(self._settings().get('default_toolhead', 0)) == 1:
            name = 'extruder1'
        ex = self.printer.lookup_object(name, None)
        return float(getattr(ex, 'nozzle_diameter', .4))

    def _ready(self):
        self.gcode_move = self.printer.lookup_object('gcode_move')
        self.toolhead = self.printer.lookup_object('toolhead')
        self.margin = span(tip_diameter(self._nozzle()), self.take - 1 + self.max_retries) / 2.
        for name, run in (('BEACON_AUTO_CALIBRATE', self._calibrate), ('SAVE_GCODE_STATE', self._save_state),
                          ('RESTORE_GCODE_STATE', self._restore_state)):
            desc = self.gcode.get_command_help().get(name)
            orig = self.gcode.register_command(name, None)
            if orig is None:
                continue
            self.gcode.register_command(name, (lambda o, r: lambda gcmd: r(o, gcmd))(orig, run), desc=desc)

    # ---- our part of the Z offset
    def _shift(self, d):
        """Change the G-code Z offset by d without moving (as SET_GCODE_OFFSET Z_ADJUST=d MOVE=0)."""
        self.gcode_move.base_position[2] += d
        self.gcode_move.homing_position[2] += d

    def _set(self, value):
        self._shift(value - self.applied)
        self.applied = value

    def _save_state(self, orig, gcmd):
        orig(gcmd)
        self.saved[gcmd.get('NAME', 'default')] = self.applied

    def _restore_state(self, orig, gcmd):
        orig(gcmd)
        # the saved offset has the correction of that moment in it: bring it up to date
        before = self.saved.get(gcmd.get('NAME', 'default'), self.applied)
        if abs(self.applied - before) > 1e-9:
            self._shift(self.applied - before)

    def _homed(self, homing_state, rails=None):
        if 2 in homing_state.get_axes() and self.applied:
            self._set(0.)

    # ---- BEACON_AUTO_CALIBRATE
    def _calibrate(self, orig, gcmd):
        self._set(0.)
        params = dict(gcmd.get_command_parameters())
        skip = str(params.pop('SKIP_MULTIPOINT_PROBING', '')).lower() in ('1', 'true', 'yes')
        if 'SKIP_MULTIPOINT_PROBING' in gcmd.get_command_parameters():
            line = gcmd.get_command() + ''.join(' %s=%s' % kv for kv in params.items())
            gcmd = self.gcode.create_gcode_command(gcmd.get_command(), line, params)
        if skip or self.disabled:
            return orig(gcmd)
        centre = self.toolhead.get_position()[:2]
        orig(gcmd)
        homed = self.toolhead.get_status(self._now())['homed_axes']
        if any(a not in homed for a in 'xyz'):
            raise gcmd.error("True zero correction: home all axes first")
        try:
            self._correct(gcmd, centre)
        except TrueZeroError as e:
            raise gcmd.error("Beacon: true zero correction failed: %s. Clean the nozzle tip and check the sheet around "
                             "the Z-home spot (%.0f, %.0f), then try again" % (e, centre[0], centre[1]))

    def _correct(self, gcmd, centre):
        s = self._settings()
        st = self.toolhead.get_status(self._now())
        amin, amax = st['axis_minimum'], st['axis_maximum']
        lo = [amin[0], amin[1]]
        hi = [amax[0], amax[1]]
        tip = tip_diameter(self._nozzle())
        session = Session(self.take, self.max_retries, self.high, self.low, None)
        half = span(tip, session.count()) / 2.
        for area in (('rect', lo, hi), self.area):
            if not fits(area, centre, half):
                raise TrueZeroError("the %.1f mm square of touches around %.1f, %.1f doesn't fit inside the touch area"
                                    % (2 * half, centre[0], centre[1]))
        points = spots(session.count(), centre, half, tip, random.Random())
        beacon = self.printer.lookup_object('beacon')
        lift = float(getattr(beacon, 'trigger_distance', 2.))
        travel, zs = float(s.get('macro_travel_speed', 150.)) * 60, float(s.get('macro_z_speed', 15.)) * 60
        touch = ('PROBE PROBE_METHOD=contact SAMPLES=3 SAMPLES_DROP=1 SAMPLES_TOLERANCE_RETRIES=10' if self.careful
                 else 'PROBE PROBE_METHOD=contact SAMPLES=1 SAMPLES_DROP=0')

        def probe(x, y):
            self.gcode.run_script_from_command('G90\nG0 Z%.3f F%.0f\nG0 X%.3f Y%.3f F%.0f\n%s'
                                               % (lift, zs, x, y, travel, touch))
            return float(beacon.get_status(self._now())['last_z_result'])
        session.probe = probe
        try:
            value, self.touches, thrown = session.run(points)
        finally:
            if 'z' in self.toolhead.get_status(self._now())['homed_axes'] and self.toolhead.get_position()[2] < lift:
                self.toolhead.manual_move([None, None, lift], zs / 60.)
        self.thrown = len(thrown)
        if value < SAFETY:
            raise TrueZeroError("the correction came out at %.3f mm, below the %.1f mm safety limit" % (value, SAFETY))
        self._set(value)
        gcmd.respond_info("Beacon: true zero correction %.3f mm (%d touches, %d thrown away)"
                          % (value, self.touches, self.thrown))

    def get_status(self, eventtime):
        return {'correction': self.applied, 'touches': self.touches, 'thrown_away': self.thrown,
                'margin': self.margin, 'disabled': self.disabled or not self.has_beacon}


def load_config(config):
    return RavenTrueZero(config)

# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Beacon scan compensation (docs/design-scan-compensation.md in RavenOS-Configurator, §6b part 1). Our own
# code. Plain Python: no numpy or scipy needed.
#
# The Beacon's scan sees some sheets (texture, magnets, the heater's pattern) a little higher or lower than the nozzle
# does. Once, at many points, the nozzle touches the bed and the Beacon scans the same spot; touch minus scan is saved
# as a compensation mesh (a normal [bed_mesh <name>] profile with our extra fields). After every Beacon scan mesh at
# print start that difference is added.
#
#   [raven_scan_comp]
#   max_retried: 20      % of the touches that may need a second go (dirt, ooze) before nothing is saved
#   max_jump: 0.3        mm: two neighbouring points of the result further apart than this = nothing is saved
#
#   _RAVEN_SCAN_COMP_MEASURE [PROFILE=auto] [DESIRED_SPACING=10] [KEEP_TEMP_MESHES=0]   the measuring part of
#       BEACON_CREATE_SCAN_COMPENSATION_MESH (macros/beacon.cfg): heated, levelled and touched before
#   BEACON_APPLY_SCAN_COMPENSATION [PROFILE=auto]     add a compensation mesh to the loaded Beacon scan mesh
#   _RAVEN_SCAN_COMP_CHECK [PROFILE=auto] [BED_TEMP=] [STRICT=0]   START_PRINT, before anything moves: is there one?
#   _TEST_COMPENSATION_MESH_AUTO_SELECTION [BED_TEMP=]   which one "auto" picks
#   BED_MESH_CALIBRATE   the new mesh gets marked as a scan or touch mesh, with the bed temperature
#
# saved compensation meshes (ratos_mesh_kind …) are read too, so a printer's existing one from an older setup keeps working.
#
#   status: profiles {name: bed °C} (compensation meshes), last_applied, last_made
import logging
import math

KIND, BED_TEMP, METHOD, NOTES, BOUNDS, USED = (
    'raven_mesh_kind', 'raven_bed_temp', 'raven_probe_method', 'raven_notes', 'raven_mesh_bounds', 'raven_compensation')
RATOS = {'ratos_mesh_kind': KIND, 'ratos_bed_temp': BED_TEMP, 'ratos_beacon_probe_method': METHOD}
MEASURED, COMPENSATION, COMPENSATED = 'measured', 'compensation', 'compensated'
SCANS = ('proximity', 'proximity_automatic')
TEMP_MARGIN = 15.          # °C: further away = warning (or stop, by setting)
RETRY_LIMIT = 0.075        # mm: a single touch this far from the previous one is done again with 3 touches
OFF_AXIS = 2.              # mm: the Beacon this far beside the row at most for rows lined up with it
MULTI_SPACING = 25.        # mm: points further apart get 3 touches each and no local-low filter
TOUCH_S, SCAN_S = 5., 1.5  # s per touch / scan, for the time estimate


class ScanCompError(Exception):
    pass


# --------------------------------------------------------------------------------------- maths (no Klipper needed)
def plan(lo, hi, offset, desired, minimum):
    """Grid and order for the measuring. lo/hi: the nozzle area where nozzle and Beacon both reach the bed.
    Returns dict: aligned (rows lined up with the Beacon), primary ('x'/'y' for aligned), nx, ny, xs, ys,
    actions [(touch?, ix, iy, head_x, head_y)], multi (3 touches per point)."""
    if desired < minimum:
        raise ScanCompError("the spacing (%.1f mm) is below the smallest allowed (%.1f mm)" % (desired, minimum))
    ox, oy = offset
    if math.hypot(ox, oy) < 5.:
        raise ScanCompError("the Beacon's offset (%.1f, %.1f) can't be right: it sits beside the nozzle" % (ox, oy))
    primary = 'x' if abs(ox) > abs(oy) else 'y'
    p_off, s_off = (ox, oy) if primary == 'x' else (oy, ox)
    aligned = abs(s_off) <= OFF_AXIS and abs(p_off) >= minimum
    span = (hi[0] - lo[0], hi[1] - lo[1])
    if aligned:
        div = max(1, int(round(abs(p_off) / desired)))
        if div > 1 and abs(p_off) / div < minimum:
            div -= 1
        sx = sy = round(abs(p_off) / div, 2)
        nx, ny = int(span[0] / sx + 1e-9) + 1, int(span[1] / sy + 1e-9) + 1
    else:
        nx = max(4, int(span[0] / desired + 1))
        ny = max(4, int(span[1] / desired + 1))
        sx = math.floor(span[0] / (nx - 1) * 100) / 100
        sy = math.floor(span[1] / (ny - 1) * 100) / 100
    if nx < 4 or ny < 4 or sx < 1. or sy < 1.:
        raise ScanCompError("the area both the nozzle and the Beacon reach (X %.0f to %.0f, Y %.0f to %.0f) is too small"
                            % (lo[0], hi[0], lo[1], hi[1]))
    xs = [round(lo[0] + i * sx, 4) for i in range(nx)]
    ys = [round(lo[1] + j * sy, 4) for j in range(ny)]
    actions = []
    if aligned:
        # one row at a time along the Beacon's side, back and forth; in each row the head only moves one way, touches
        # and scans in the order the head passes their spots (the Beacon leads or trails the nozzle)
        rows, cols = (ny, nx) if primary == 'x' else (nx, ny)
        for r in range(rows):
            way = 1 if r % 2 == 0 else -1
            row = []
            for c in range(cols):
                ix, iy = (c, r) if primary == 'x' else (r, c)
                x, y = xs[ix], ys[iy]
                row.append((True, ix, iy, x, y))
                row.append((False, ix, iy, round(x - ox, 4), round(y - oy, 4)))
            at = 3 if primary == 'x' else 4
            row.sort(key=lambda a: (a[at] * way, not a[0]))
            actions += row
    else:
        for iy in range(ny):
            order = range(nx) if iy % 2 == 0 else range(nx - 1, -1, -1)
            for ix in order:
                x, y = xs[ix], ys[iy]
                actions.append((True, ix, iy, x, y))
                actions.append((False, ix, iy, round(x - ox, 4), round(y - oy, 4)))
    multi = not aligned and max(sx, sy) > MULTI_SPACING
    return {'aligned': aligned, 'primary': primary, 'nx': nx, 'ny': ny, 'xs': xs, 'ys': ys, 'actions': actions,
            'multi': multi, 'spacing': (sx, sy)}


def _plane(pts):
    """Least-squares plane v = a + b*dx + c*dy through [(dx, dy, v)] -> (a, b, c)."""
    n = float(len(pts))
    sx = sum(p[0] for p in pts); sy = sum(p[1] for p in pts); sv = sum(p[2] for p in pts)
    sxx = sum(p[0] * p[0] for p in pts); syy = sum(p[1] * p[1] for p in pts); sxy = sum(p[0] * p[1] for p in pts)
    sxv = sum(p[0] * p[2] for p in pts); syv = sum(p[1] * p[2] for p in pts)
    m = [[n, sx, sy, sv], [sx, sxx, sxy, sxv], [sy, sxy, syy, syv]]
    for c in range(3):
        piv = max(range(c, 3), key=lambda r: abs(m[r][c]))
        m[c], m[piv] = m[piv], m[c]
        for r in range(3):
            if r != c and m[c][c]:
                f = m[r][c] / m[c][c]
                m[r] = [a - f * b for a, b in zip(m[r], m[c])]
    return tuple(m[k][3] / m[k][k] if m[k][k] else 0. for k in range(3))


def local_low(data):
    """Nozzle touches on a textured sheet land on the peaks. Local-low filter: each point becomes the
    weighted average (closer counts more) of the lower half of its 5 x 5 neighbours. Ours ranks the neighbours by their
    height above the patch's slope and moves each one along that slope to the point before averaging, so a tilted or
    bowed bed isn't pulled low. The slope: a plane through the 5 x 5, then again through the
    lower half only, so the peaks don't tilt it."""
    ny, nx = len(data), len(data[0])
    out = []
    for j in range(ny):
        row = []
        for i in range(nx):
            near = [(di, dj, data[j + dj][i + di]) for dj in range(-2, 3) for di in range(-2, 3)
                    if 0 <= j + dj < ny and 0 <= i + di < nx]
            low = near
            for _ in range(2):
                _, b, c = _plane(low)
                low = sorted(near, key=lambda p: p[2] - b * p[0] - c * p[1])[:len(near) // 2]
            w = [1. / (math.hypot(di, dj) + 1.) for di, dj, _ in low]
            row.append(sum((v - b * di - c * dj) * wi for (di, dj, v), wi in zip(low, w)) / sum(w))
        out.append(row)
    return out


def deridge(data, primary):
    """Rows measured one after another leave stripes between rows: smooth across the rows (1/4, 1/2, 1/4)."""
    ny, nx = len(data), len(data[0])
    if primary == 'x':
        get = lambda j, i: data[min(max(j, 0), ny - 1)][i]
        out = [[0.] * nx for _ in range(ny)]
        for j in range(ny):
            for i in range(nx):
                if j == 0 or j == ny - 1:
                    out[j][i] = .5 * data[j][i] + .5 * data[1 if j == 0 else ny - 2][i]
                else:
                    out[j][i] = .25 * get(j - 1, i) + .5 * data[j][i] + .25 * get(j + 1, i)
        return out
    return [list(r) for r in zip(*deridge([list(c) for c in zip(*data)], 'x'))]


def fill_gaps(data):
    """Points without a value (None: a faulty region of the bed) get a smooth fill from their neighbours."""
    ny, nx = len(data), len(data[0])
    gaps = [(j, i) for j in range(ny) for i in range(nx) if data[j][i] is None]
    if not gaps:
        return data
    known = [v for row in data for v in row if v is not None]
    if not known:
        raise ScanCompError("no point outside the faulty regions")
    mean = sum(known) / len(known)
    out = [[v if v is not None else mean for v in row] for row in data]
    for _ in range(5000):
        worst = 0.
        for j, i in gaps:
            nb = [out[jj][ii] for jj, ii in ((j - 1, i), (j + 1, i), (j, i - 1), (j, i + 1)) if 0 <= jj < ny and 0 <= ii < nx]
            v = sum(nb) / len(nb)
            worst = max(worst, abs(v - out[j][i]))
            out[j][i] = v
        if worst < 1e-7:
            break
    return out


def compensation(touch, scan, g):
    """Touches and scans (gaps already filled) -> (touch, scan after de-ridging, filtered touch, touch - scan).
    The touches are filtered before de-ridging: de-ridging bends the edge rows a little, and the filter
    would take that bend for texture. De-ridging is linear, so the bed's own shape still cancels out in touch - scan."""
    low = touch if g['multi'] else local_low(touch)
    if g['aligned']:
        touch, scan, low = deridge(touch, g['primary']), deridge(scan, g['primary']), deridge(low, g['primary'])
    comp = [[low[j][i] - scan[j][i] for i in range(len(scan[0]))] for j in range(len(scan))]
    return touch, scan, low, comp


def worst_jump(data, xs, ys):
    """Biggest difference between two neighbouring points: (mm, (x, y), (x, y))."""
    best = (0., None, None)
    for j in range(len(data)):
        for i in range(len(data[0])):
            for jj, ii in ((j, i + 1), (j + 1, i)):
                if jj < len(data) and ii < len(data[0]):
                    d = abs(data[jj][ii] - data[j][i])
                    if d > best[0]:
                        best = (d, (xs[i], ys[j]), (xs[ii], ys[jj]))
    return best


def kind_of(params):
    return params.get(KIND, params.get('ratos_mesh_kind'))


def temp_of(params):
    t = params.get(BED_TEMP, params.get('ratos_bed_temp'))
    return None if t is None else float(t)


def method_of(params):
    return params.get(METHOD, params.get('ratos_beacon_probe_method'))


def pick(profiles, bed_temp):
    """auto: the compensation mesh made at the closest bed temperature. profiles: {name: mesh params}.
    Returns (name, its °C, difference); two at the same temperature = can't choose."""
    comp = {n: temp_of(p) for n, p in profiles.items() if kind_of(p) == COMPENSATION and temp_of(p) is not None}
    if not comp:
        raise ScanCompError("there is no scan compensation mesh yet")
    best = min(abs(t - bed_temp) for t in comp.values())
    near = sorted((t, n) for n, t in comp.items() if abs(t - bed_temp) == best)
    temps = [t for t, _ in near]
    if len(set(temps)) != len(temps):
        raise ScanCompError("more than one compensation mesh fits (%s): delete one, or set variable_beacon_scan_"
                            "compensation_profile to the one to use" % ', '.join("'%s' %g °C" % (n, t) for t, n in near))
    t, n = near[-1]
    return n, t, best


# ------------------------------------------------------------------------------------------------ Klipper module
class RavenScanComp:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.max_retried = config.getfloat('max_retried', 20., minval=0., maxval=100.)
        self.max_jump = config.getfloat('max_jump', .3, above=0.)
        self.last_applied = self.last_made = ''
        self.offset_result = {}
        self.extra = {}
        self.area = None
        # our extra fields on saved meshes, and the older setup's: read now, or Klipper calls them unknown options
        for sec in config.get_prefix_sections('bed_mesh '):
            name = sec.get_name().split(' ', 1)[1]
            got = {}
            for opt in sec.get_prefix_options('raven_') + sec.get_prefix_options('ratos_'):
                got[RATOS.get(opt, opt)] = sec.get(opt)
            if got:
                if BED_TEMP in got:
                    try:
                        got[BED_TEMP] = float(got[BED_TEMP])
                    except ValueError:
                        del got[BED_TEMP]
                self.extra[name] = got
        self.has_beacon = config.has_section('beacon')
        if not self.has_beacon or not config.has_section('bed_mesh'):
            return
        mesh = config.getsection('bed_mesh')
        beacon = config.getsection('beacon')
        if mesh.get('mesh_radius', None, note_valid=False) is not None:
            return
        lo = mesh.getfloatlist('mesh_min', count=2, note_valid=False)
        hi = mesh.getfloatlist('mesh_max', count=2, note_valid=False)
        lo, hi = (min(lo[0], hi[0]), min(lo[1], hi[1])), (max(lo[0], hi[0]), max(lo[1], hi[1]))
        self.offset = (beacon.getfloat('x_offset', 0., note_valid=False), beacon.getfloat('y_offset', 0., note_valid=False))
        self.trigger = beacon.getfloat('trigger_distance', 2., note_valid=False)
        # the nozzle's area where the nozzle and the Beacon are both over the mesh area (as Beacon's own touch mesh)
        a_lo = [max(lo[k] - self.offset[k], lo[k]) for k in (0, 1)]
        a_hi = [min(hi[k] - self.offset[k], hi[k]) for k in (0, 1)]
        c_lo = beacon.getfloatlist('contact_mesh_min', None, count=2, note_valid=False)
        c_hi = beacon.getfloatlist('contact_mesh_max', None, count=2, note_valid=False)
        if c_lo is not None:
            a_lo = [max(a_lo[k], c_lo[k]) for k in (0, 1)]
        if c_hi is not None:
            a_hi = [min(a_hi[k], c_hi[k]) for k in (0, 1)]
        self.area = (tuple(a_lo), tuple(a_hi))
        self.faulty = []
        for i in range(1, 100):
            a = mesh.getfloatlist('faulty_region_%d_min' % i, None, count=2, note_valid=False)
            if a is None:
                break
            b = mesh.getfloatlist('faulty_region_%d_max' % i, count=2, note_valid=False)
            self.faulty.append((min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])))
        for name, fn, desc in (
                ('_RAVEN_SCAN_COMP_MEASURE', self.cmd_MEASURE, "Measure and save a scan compensation mesh (internal)"),
                ('BEACON_APPLY_SCAN_COMPENSATION', self.cmd_APPLY, "Add a scan compensation mesh to the loaded Beacon scan mesh"),
                ('_RAVEN_SCAN_COMP_CHECK', self.cmd_CHECK, "Is there a scan compensation mesh for this print (internal)"),
                ('_TEST_COMPENSATION_MESH_AUTO_SELECTION', self.cmd_TEST, "Which scan compensation mesh 'auto' picks"),
                ('_RAVEN_BEACON_OFFSET_SPOTS', self.cmd_SPOTS, "Touch minus scan at 9 spots (internal)")):
            self.gcode.register_command(name, fn, desc=desc)
        self.printer.register_event_handler('klippy:connect', self._connect)
        # after raven_probe's own wrapper ("ready"), so ours is the outer one
        self.printer.register_event_handler('klippy:ready', self._ready)

    def _connect(self):
        self.bed_mesh = self.printer.lookup_object('bed_mesh')
        self.toolhead = self.printer.lookup_object('toolhead')
        self.beacon = self.printer.lookup_object('beacon')
        self.trigger = float(getattr(self.beacon, 'trigger_distance', self.trigger))
        for name, extra in self.extra.items():
            prof = self.bed_mesh.pmgr.get_profiles().get(name)
            if prof is not None:
                prof['mesh_params'].update(extra)

    def _ready(self):
        orig = self.gcode.register_command('BED_MESH_CALIBRATE', None)
        if orig is None:
            return
        desc = "Perform Mesh Bed Leveling"

        def run(gcmd):
            orig(gcmd)
            self._mark(gcmd)
        self.gcode.register_command('BED_MESH_CALIBRATE', run, desc=desc)

    # ---- helpers
    def _now(self):
        return self.printer.get_reactor().monotonic()

    def _settings(self):
        m = self.printer.lookup_object('gcode_macro RavenOS', None)
        return m.get_status(0.) if m is not None else {}

    def _bed_temp(self):
        bed = self.printer.lookup_object('heater_bed', None)
        if bed is None:
            return 0.
        st = bed.get_status(self._now())
        return round(st['target'] if st['target'] > 0 else st['temperature'], 1)

    def _profiles(self):
        return {n: p['mesh_params'] for n, p in self.bed_mesh.pmgr.get_profiles().items()}

    def _set_fields(self, name, fields, drop=()):
        """Write our fields onto a saved profile (this session and the next SAVE_CONFIG)."""
        prof = self.bed_mesh.pmgr.get_profiles().get(name)
        if prof is None:
            return
        configfile = self.printer.lookup_object('configfile')
        for k in drop:
            prof['mesh_params'].pop(k, None)
        for k, v in fields.items():
            prof['mesh_params'][k] = v
            configfile.set('bed_mesh ' + name, k, v)

    def _mark(self, gcmd):
        mesh = self.bed_mesh.get_mesh()
        if mesh is None:
            return
        how = gcmd.get('PROBE_METHOD', getattr(self.beacon, 'default_probe_method', 'proximity')).lower()
        if how != 'proximity':
            how = 'contact'
        elif gcmd.get('METHOD', 'beacon').lower() == 'automatic':
            how = 'proximity_automatic'
        fields = {KIND: MEASURED, BED_TEMP: self._bed_temp(), METHOD: how}
        params = mesh.get_mesh_params()
        params.pop(USED, None)
        params.update(fields)
        self._set_fields(mesh.get_profile_name(), fields, drop=(USED,))

    def _zmesh(self, name, params, points):
        from . import bed_mesh
        z = bed_mesh.ZMesh(params, name)
        try:
            z.build_mesh(points)
        except bed_mesh.BedMeshError as e:
            raise ScanCompError("mesh '%s': %s" % (name, e))
        return z

    def _choose(self, profile, bed_temp):
        profiles = self._profiles()
        if profile.lower() == 'auto':
            name, t, diff = pick(profiles, bed_temp)
        else:
            if profile not in profiles:
                raise ScanCompError("there is no saved mesh '%s'" % profile)
            if kind_of(profiles[profile]) != COMPENSATION or temp_of(profiles[profile]) is None:
                raise ScanCompError("'%s' is not a scan compensation mesh" % profile)
            name, t = profile, temp_of(profiles[profile])
            diff = abs(t - bed_temp)
        return name, t, diff

    def _far(self, name, t, bed_temp):
        return ("Scan compensation mesh '%s' was made with the bed at %g °C, this print's bed is %g °C (%g °C apart). "
                "The first layer may be less even: make one at this temperature with BEACON_CREATE_SCAN_COMPENSATION_MESH "
                "BED_TEMP=%g" % (name, t, bed_temp, abs(t - bed_temp), round(bed_temp)))

    # ---- commands
    def cmd_TEST(self, gcmd):
        bed = gcmd.get_float('BED_TEMP', self._bed_temp())
        try:
            name, t, diff = self._choose('auto', bed)
        except ScanCompError as e:
            raise gcmd.error("Scan compensation: %s" % e)
        gcmd.respond_info("Scan compensation for a %g °C bed: '%s' (made at %g °C, %g °C apart)" % (bed, name, t, diff))

    def cmd_CHECK(self, gcmd):
        bed = gcmd.get_float('BED_TEMP', 0.) or self._bed_temp()
        profile = gcmd.get('PROFILE', 'auto').strip() or 'auto'
        try:
            name, t, diff = self._choose(profile, bed)
        except ScanCompError as e:
            raise gcmd.error(
                "Beacon scan compensation: %s. Run BEACON_RAVENOS_CALIBRATE (or BEACON_CREATE_SCAN_COMPENSATION_MESH "
                "BED_TEMP=%g), or switch it off with variable_beacon_scan_compensation_enable: False" % (e, round(bed) or 85))
        if bed > 0 and diff > TEMP_MARGIN:
            if gcmd.get_int('STRICT', 0):
                raise gcmd.error(self._far(name, t, bed) + ". Stopped (beacon_scan_compensation_bed_temp_mismatch_is_error)")
            self.gcode.respond_raw('!! ' + self._far(name, t, bed))

    def cmd_APPLY(self, gcmd):
        profile = gcmd.get('PROFILE', 'auto').strip() or 'auto'
        mesh = self.bed_mesh.get_mesh()
        if mesh is None:
            raise gcmd.error("Scan compensation: no bed mesh is loaded")
        params = mesh.get_mesh_params()
        name = mesh.get_profile_name()
        if kind_of(params) == COMPENSATED:
            raise gcmd.error("Scan compensation: mesh '%s' already has it" % name)
        if kind_of(params) != MEASURED or method_of(params) not in SCANS:
            raise gcmd.error("Scan compensation: mesh '%s' isn't a Beacon scan" % name)
        bed = temp_of(params) or 0.
        try:
            comp_name, t, diff = self._choose(profile, bed)
            if comp_name == name:
                raise ScanCompError("the scan and the compensation mesh are the same ('%s')" % name)
            cp = self._profiles()[comp_name]
            comp = self._zmesh(comp_name, dict(cp), self.bed_mesh.pmgr.get_profiles()[comp_name]['points'])
        except ScanCompError as e:
            raise gcmd.error("Scan compensation: %s" % e)
        if diff > TEMP_MARGIN:
            self.gcode.respond_raw('!! ' + self._far(comp_name, t, bed))
        pts = mesh.get_probed_matrix()
        ny, nx = len(pts), len(pts[0])
        sx = (params['max_x'] - params['min_x']) / (nx - 1)
        sy = (params['max_y'] - params['min_y']) / (ny - 1)
        new = [[pts[j][i] + comp.calc_z(params['min_x'] + i * sx, params['min_y'] + j * sy) for i in range(nx)]
               for j in range(ny)]
        p = type(params)(params)
        p[KIND] = COMPENSATED
        p[USED] = comp_name
        try:
            z = self._zmesh(name, p, new)
        except ScanCompError as e:
            raise gcmd.error("Scan compensation: %s" % e)
        self.bed_mesh.set_mesh(z)
        if name in self.bed_mesh.pmgr.get_profiles():
            self.bed_mesh.pmgr.save_profile(name)
        self.last_applied = comp_name
        gcmd.respond_info("Scan compensation: mesh '%s' + '%s' (made at %g °C)" % (name, comp_name, t))

    def _probe(self, touch, x, y, ref, s):
        """One nozzle touch at x, y (the nozzle) or one scan with the head at x, y. Returns (mm, retried)."""
        travel, zs = float(s.get('macro_travel_speed', 150.)) * 60, float(s.get('macro_z_speed', 15.)) * 60
        self.gcode.run_script_from_command('G90\nG0 Z%.3f F%.0f\nG0 X%.3f Y%.3f F%.0f' % (self.trigger, zs, x, y, travel))
        beacon = self.printer.lookup_object('beacon')
        if not touch:
            self.gcode.run_script_from_command('PROBE PROBE_METHOD=proximity SAMPLES=1 SAMPLES_DROP=0')
            return float(beacon.get_status(self._now())['last_z_result']), False
        many = 'PROBE PROBE_METHOD=contact SAMPLES=3 SAMPLES_DROP=1 SAMPLES_TOLERANCE_RETRIES=15'
        if ref is None:
            self.gcode.run_script_from_command(many)
            return float(beacon.get_status(self._now())['last_z_result']), False
        self.gcode.run_script_from_command('PROBE PROBE_METHOD=contact SAMPLES=1 SAMPLES_DROP=0')
        z = float(beacon.get_status(self._now())['last_z_result'])
        if abs(z - ref) <= RETRY_LIMIT:
            return z, False
        self.gcode.run_script_from_command('G0 Z%.3f F%.0f\n%s' % (self.trigger, zs, many))
        return float(beacon.get_status(self._now())['last_z_result']), True

    def _reach(self):
        """The measured area: inside the mesh area, and only where the head can go for the touch (nozzle over the
        point) as well as for the scan (Beacon over the point)."""
        st = self.toolhead.get_status(self._now())
        amin, amax = st['axis_minimum'], st['axis_maximum']
        lo = [max(self.area[0][k], amin[k], amin[k] + self.offset[k]) for k in (0, 1)]
        hi = [min(self.area[1][k], amax[k], amax[k] + self.offset[k]) for k in (0, 1)]
        return tuple(lo), tuple(hi)

    def _faulty(self, x, y):
        return any(a < x < b and c < y < d for a, b, c, d in self.faulty)

    def _save(self, name, fields, lo, hi, points):
        cfg = self.bed_mesh.bmc.mesh_config
        ny, nx = len(points), len(points[0])
        params = {'min_x': lo[0], 'max_x': hi[0], 'min_y': lo[1], 'max_y': hi[1], 'x_count': nx, 'y_count': ny,
                  'mesh_x_pps': int(cfg.get('mesh_x_pps', 2)), 'mesh_y_pps': int(cfg.get('mesh_y_pps', 2)),
                  'algo': 'bicubic', 'tension': float(cfg.get('tension', .2))}
        if max(params['mesh_x_pps'], params['mesh_y_pps']) == 0:
            params['algo'] = 'direct'
        params.update(fields)
        self.bed_mesh.set_mesh(self._zmesh(name, params, points))
        # save_profile writes every field of the mesh, ours included
        self.bed_mesh.pmgr.save_profile(name)
        # a compensation mesh is never a bed mesh to print with
        self.bed_mesh.set_mesh(None)

    def cmd_MEASURE(self, gcmd):
        try:
            self._measure(gcmd)
        except ScanCompError as e:
            raise gcmd.error("Scan compensation: %s. Nothing saved." % e)

    def _measure(self, gcmd):
        if self.area is None:
            raise ScanCompError("needs a [bed_mesh] with mesh_min / mesh_max (round beds aren't supported)")
        if 'xyz' not in self.toolhead.get_status(self._now())['homed_axes']:
            # never "home first" (user 2026-12-14)
            self.gcode.run_script_from_command('G28\n_RAVEN_Z_HOMED')
        s = self._settings()
        desired = gcmd.get_float('DESIRED_SPACING', float(s.get('beacon_scan_compensation_desired_spacing', 10.)), above=0.)
        minimum = gcmd.get_float('MINIMUM_SPACING', desired * .8, above=0.)
        keep = gcmd.get('KEEP_TEMP_MESHES', '0').lower() in ('1', 'true', 'yes')
        bed = self._bed_temp()
        profile = gcmd.get('PROFILE', 'auto').strip() or 'auto'
        if profile.lower() == 'auto':
            base = profile = 'compensation_bed_%dC' % round(bed)
            n = 0
            while profile in self.bed_mesh.pmgr.get_profiles():
                n += 1
                profile = '%s_%d' % (base, n)
        lo, hi = self._reach()
        g = plan(lo, hi, self.offset, desired, minimum)
        nx, ny, xs, ys = g['nx'], g['ny'], g['xs'], g['ys']
        points = nx * ny
        minutes = math.ceil(points * ((3 if g['multi'] else 1) * TOUCH_S + SCAN_S) / 60.)
        gcmd.respond_info(
            "Scan compensation '%s': %d x %d points, %.1f mm apart, X %.1f to %.1f, Y %.1f to %.1f, %s. About %d min."
            % (profile, nx, ny, g['spacing'][0], xs[0], xs[-1], ys[0], ys[-1],
               "rows lined up with the Beacon" if g['aligned'] else "point by point", minutes))
        touch = [[None] * nx for _ in range(ny)]
        scan = [[None] * nx for _ in range(ny)]
        ref, retried, skipped, step = None, 0, 0, max(1, len(g['actions']) // 10)
        for k, (is_touch, ix, iy, hx, hy) in enumerate(g['actions']):
            if is_touch:
                z, again = self._probe(True, hx, hy, None if g['multi'] else ref, s)
                touch[iy][ix], ref = z, z
                retried += again
            elif self._faulty(xs[ix], ys[iy]):
                skipped += 1
            else:
                scan[iy][ix] = self._probe(False, hx, hy, None, s)[0]
            if (k + 1) % step == 0:
                pct = 100. * (k + 1) / len(g['actions'])
                self.gcode.run_script_from_command('M117 Scan compensation %d%%' % pct)
                if retried > self.max_retried / 100. * points:
                    break
        self.gcode.run_script_from_command('G0 Z%.3f F%.0f\nM117' % (max(self.trigger, 5.), float(s.get('macro_z_speed', 15.)) * 60))
        if retried > self.max_retried / 100. * points:
            raise ScanCompError("%d touches had to be done again (more than %g %%): a dirty nozzle, ooze or filament "
                                "on the bed. Clean the nozzle and the bed and run it again" % (retried, self.max_retried))
        if skipped:
            gcmd.respond_info("Scan compensation: %d scan points in faulty regions are filled in from their neighbours"
                              % skipped)
            scan = fill_gaps(scan)
        touch, scan, low, comp = compensation(touch, scan, g)
        notes = "%s, %d touches done again" % ("rows lined up" if g['aligned'] else "point by point", retried)
        if g['aligned']:
            notes += ", de-ridged across %s rows" % g['primary']
        jump, a, b = worst_jump(comp, xs, ys)
        if jump > self.max_jump:
            raise ScanCompError("between X %.0f Y %.0f and X %.0f Y %.0f the difference jumps by %.2f mm (more than "
                                "%.2f): dirt on the nozzle or the bed, or the sheet lifts there. Check and run it again"
                                % (a[0], a[1], b[0], b[1], jump, self.max_jump))
        lo, hi = (xs[0], ys[0]), (xs[-1], ys[-1])
        fields = {KIND: COMPENSATION, BED_TEMP: bed, METHOD: 'touch_and_scan', NOTES: notes,
                  BOUNDS: '%.2f,%.2f,%.2f,%.2f' % (lo[0], lo[1], hi[0], hi[1])}
        if keep:
            for suffix, data in (('_TOUCH', touch), ('_SCAN', scan), ('_TOUCH_FILTERED', low)):
                self._save(profile + suffix, dict(fields, **{KIND: MEASURED}), lo, hi, data)
        self._save(profile, fields, lo, hi, comp)
        flat = [v for row in comp for v in row]
        self.last_made = profile
        logging.info("raven_scan_comp: saved '%s' %dx%d, %s", profile, nx, ny, notes)
        gcmd.respond_info("Scan compensation mesh '%s' saved (bed %g °C): corrections %.3f to %.3f mm, %d touches done "
                          "again" % (profile, bed, min(flat), max(flat), retried))

    def cmd_SPOTS(self, gcmd):
        """BEACON_MEASURE_BEACON_OFFSET: at the middle of the area nozzle and Beacon both reach and at 8 spots 20 mm
        inside its edges, the nozzle touches and the Beacon scans the same spot (BEACON_OFFSET_COMPARE). Each spot
        against the middle; the biggest difference says whether scan compensation is needed."""
        if self.area is None:
            raise gcmd.error("Beacon offset: needs a [bed_mesh] with mesh_min / mesh_max")
        s = self._settings()
        (x0, y0), (x1, y1) = self._reach()
        mx, my = (x0 + x1) / 2., (y0 + y1) / 2.
        x0, y0, x1, y1 = min(x0 + 20., mx), min(y0 + 20., my), max(x1 - 20., mx), max(y1 - 20., my)
        spots = (('middle', mx, my), ('front left', x0, y0), ('front', mx, y0), ('front right', x1, y0),
                 ('right', x1, my), ('back right', x1, y1), ('back', mx, y1), ('back left', x0, y1), ('left', x0, my))
        travel, zs = float(s.get('macro_travel_speed', 150.)) * 60, float(s.get('macro_z_speed', 15.)) * 60
        found = {}
        for name, x, y in spots:
            self.gcode.run_script_from_command('G90\nG0 Z5 F%.0f\nG0 X%.3f Y%.3f F%.0f\nBEACON_OFFSET_COMPARE SAMPLES_DROP=1 SAMPLES=3'
                                               % (zs, x, y, travel))
            found[name] = float(self.beacon.get_status(self._now())['last_offset_result']['delta'])
        self.gcode.run_script_from_command('G0 Z5 F%.0f' % zs)
        mid = found.pop('middle')
        diff = {k: (v - mid) * 1000. for k, v in found.items()}
        worst = max(abs(v) for v in diff.values())
        need = worst > 50.
        word = ("very low: no scan compensation needed" if not need else
                "low: the first layer may vary a little, scan compensation helps" if worst <= 100 else
                "high: first layer problems are likely, scan compensation is strongly advised" if worst <= 150 else
                "very high: large prints will have first layer problems without scan compensation" if worst <= 200 else
                "extremely high: scan and touch disagree a lot, which points to a mechanical problem (loose Beacon or "
                "hotend, bent gantry). Find that before relying on scan compensation")
        self.offset_result = {'worst_um': round(worst, 1), 'needs_compensation': need, 'spots_um': diff}
        lines = ["Beacon offset, touch minus scan against the middle: %.0f µm at most, %s" % (worst, word)]
        lines += ["  %-12s %+7.0f µm" % (k, v) for k, v in diff.items()]
        gcmd.respond_info('\n'.join(lines))
        if worst > 100:
            self.gcode.respond_raw('!! ' + lines[0])

    def get_status(self, eventtime):
        out = {'last_applied': self.last_applied, 'last_made': self.last_made, 'profiles': {},
               'offset': self.offset_result, 'area': [list(a) for a in self.area] if self.area else None}
        bm = self.printer.lookup_object('bed_mesh', None) if self.has_beacon else None
        if bm is not None:
            out['profiles'] = {n: temp_of(p['mesh_params']) for n, p in bm.pmgr.get_profiles().items()
                               if kind_of(p['mesh_params']) == COMPENSATION}
        return out


def load_config(config):
    return RavenScanComp(config)

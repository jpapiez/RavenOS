# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Q645/Q646 (design-q645-graph-pictures): SHAPER_GRAPHS / BELT_GRAPH from the Mainsail console. Our own module.
# Each runs Klipper's own resonance sweep (TEST_RESONANCES, klippy/extras/resonance_tester.py, GPL-3.0) while it keeps
# the accelerometer's raw samples, and saves them as a RavenOS recording (the same file the Analysis page writes) in
# config/Analysis/console/. The Analysis page lists them under "Console graphs" and draws the picture from that file the
# next time it's opened (Q647 = 1: nothing else is installed on the Pi). Nothing is saved as a shaper: "Use this" on
# the page stays the only way.
#
#   [raven_graphs]           (no options; the accelerometer is the one [resonance_tester] uses)
#   SHAPER_GRAPHS [TOOLHEAD=0|1] [SENSOR=<klipper object>]   X then Y sweep (IDEX: both toolheads park first, then the
#                                                            one to measure; TOOLHEAD=1 parks again and picks T0 after)
#   BELT_GRAPH [SENSOR=<klipper object>]                     the two diagonal sweeps (A belt 1,1 and B belt 1,-1)
# Homes if needed; never during a print.
import json
import os
import struct
import time

MAGIC = b'RVNREC1\n'
FREQ_START = 5
FREQ_END = 133
DIR = os.path.join('Analysis', 'console')
BLUE = '#38bdf8'
GREEN = '#72b41a'


def rec_name(ms):
    """the page's file name: new Date(ms).toISOString() with : and . as -  ->  2026-12-22T04-12-00-000Z.rec"""
    t = time.gmtime(ms // 1000)
    return time.strftime('%Y-%m-%dT%H-%M-%S', t) + '-%03dZ.rec' % (ms % 1000)


def encode(meta, data):
    """the page's .rec format (store.ts encode): magic, header length (uint32 LE), JSON header, padding to 4 bytes,
    then float32 LE t,x,y,z per sample, sequence after sequence, t from the sequence start"""
    head = json.dumps(meta, separators=(',', ':')).encode('utf-8')
    pad = (4 - ((len(MAGIC) + 4 + len(head)) % 4)) % 4
    out = [MAGIC, struct.pack('<I', len(head)), head, b'\0' * pad]
    for samples in data:
        t0 = samples[0][0] if samples else 0.
        out.append(b''.join(struct.pack('<4f', s[0] - t0, s[1], s[2], s[3]) for s in samples))
    return b''.join(out)


def decode(buf):
    """(meta, data) of a .rec file: for the tests"""
    if buf[:len(MAGIC)] != MAGIC:
        raise ValueError('not a RavenOS recording')
    hl = struct.unpack_from('<I', buf, len(MAGIC))[0]
    hs = len(MAGIC) + 4
    meta = json.loads(buf[hs:hs + hl].decode('utf-8'))
    off = hs + hl
    off += (4 - off % 4) % 4
    data = []
    for q in meta['sequences']:
        data.append([struct.unpack_from('<4f', buf, off + 16 * i) for i in range(q['count'])])
        off += 16 * q['count']
    return meta, data


def t1_sensor(names):
    """the accelerometer on T1: a Klipper object whose name ends in _t1 / t1 (e.g. 'adxl345 toolboard_t1')"""
    for n in names:
        if n.lower().endswith('t1'):
            return n
    return None


class RavenGraphs:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        cfg = self.printer.get_start_args().get('config_file', '')
        self.cfg_dir = os.path.dirname(os.path.expanduser(cfg)) if cfg else os.path.expanduser('~/printer_data/config')
        self.chips = {}
        if config.has_section('resonance_tester'):
            rt = config.getsection('resonance_tester')
            both = rt.get('accel_chip', '').strip()
            self.chips = {'x': rt.get('accel_chip_x', both).strip(), 'y': rt.get('accel_chip_y', both).strip()}
        self.gcode.register_command('SHAPER_GRAPHS', self.cmd_SHAPER_GRAPHS, desc='RavenOS: X and Y resonance sweeps, saved for a graph picture (Analysis page)')
        self.gcode.register_command('BELT_GRAPH', self.cmd_BELT_GRAPH, desc='RavenOS: the two belt sweeps, saved for a graph picture (Analysis page)')

    # ---- helpers ----
    def _error(self, msg):
        return self.printer.command_error(msg)

    def _accelerometers(self):
        return [n for n, o in self.printer.lookup_objects() if hasattr(o, 'start_internal_client')]

    def _check(self):
        if 'resonance_tester' not in [n for n, _ in self.printer.lookup_objects()]:
            raise self._error('This needs an accelerometer and a [resonance_tester] section; this printer has none.')
        ps = self.printer.lookup_object('print_stats', None)
        if ps is not None and ps.get_status(self.printer.get_reactor().monotonic()).get('state') in ('printing', 'paused'):
            raise self._error('A print is running: graphs can only be made when the printer is idle.')

    def _home(self):
        th = self.printer.lookup_object('toolhead')
        homed = th.get_status(self.printer.get_reactor().monotonic()).get('homed_axes', '')
        if 'x' not in homed or 'y' not in homed or 'z' not in homed:
            self.gcode.respond_info('Homing first.')
            self.gcode.run_script_from_command('G28')

    def _sensor(self, gcmd, axis, toolhead):
        name = gcmd.get('SENSOR', None)
        if name is None and toolhead == 1:
            name = t1_sensor(self._accelerometers())
            if name is None:
                raise self._error('TOOLHEAD=1 needs an accelerometer on T1 (none found). Name one with SENSOR=.')
        if name is None:
            name = self.chips.get('x' if axis in ('x', '1,1') else 'y') or self.chips.get('x')
        chip = self.printer.lookup_object(name.strip(), None)
        if chip is None or not hasattr(chip, 'start_internal_client'):
            raise self._error("'%s' is not an accelerometer in this printer's config." % name)
        return name.strip(), chip

    def _sweep(self, gcmd, axis, chip):
        cli = chip.start_internal_client()
        try:
            self.gcode.run_script_from_command('TEST_RESONANCES AXIS=%s FREQ_START=%d FREQ_END=%d' % (axis, FREQ_START, FREQ_END))
        finally:
            cli.finish_measurements()
        samples = [(s.time, s.accel_x, s.accel_y, s.accel_z) for s in cli.get_samples()]
        if not samples:
            raise self._error('The accelerometer sent no data during the %s sweep.' % axis)
        return samples

    def _save(self, name, sequences, data):
        ms = int(time.time() * 1000)
        meta = {'macroId': 'console', 'macroName': name, 'created': ms, 'sequences': sequences}
        folder = os.path.join(self.cfg_dir, DIR)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, rec_name(ms))
        tmp = path + '.part'
        with open(tmp, 'wb') as f:
            f.write(encode(meta, data))
        os.replace(tmp, path)
        return os.path.join(DIR, os.path.basename(path))

    def _run(self, gcmd, name, plan, carriage):
        """plan: [(sequence name, colour, axis)]"""
        self._check()
        dc = self.printer.lookup_object('dual_carriage', None)
        before, after = [], []
        if carriage == 1 and dc is None:
            raise self._error('TOOLHEAD=1 is only for IDEX printers.')
        if dc is not None:
            mode = str(dc.get_status(self.printer.get_reactor().monotonic()).get('carriage_1', '')).lower()
            if mode in ('copy', 'mirror'):
                raise self._error('The printer is in %s mode: switch back with IDEX_SINGLE first.' % mode)
            # both toolheads to their parking spots first, so they can't meet; then the one to measure
            before = ['PARK_TOOLHEAD', 'SET_DUAL_CARRIAGE CARRIAGE=%d' % carriage]
            if carriage == 1:
                after = ['PARK_TOOLHEAD', 'SET_DUAL_CARRIAGE CARRIAGE=0']
        sensors = [self._sensor(gcmd, axis, carriage) for _, _, axis in plan]  # refuse before anything moves
        self._home()
        seqs, data = [], []
        try:
            for g in before:
                self.gcode.run_script_from_command(g)
            for i, (sname, color, axis) in enumerate(plan):
                sensor, chip = sensors[i]
                self.gcode.respond_info('%s: sweep %d to %d Hz with %s (%d of %d).' % (sname, FREQ_START, FREQ_END, sensor, i + 1, len(plan)))
                samples = self._sweep(gcmd, axis, chip)
                q = {'id': 'c%d' % i, 'name': sname, 'color': color, 'sensor': sensor, 'resonance': True, 'axis': axis, 'count': len(samples)}
                if dc is not None:
                    q['carriage'] = carriage
                seqs.append(q)
                data.append(samples)
        finally:
            for g in after:
                self.gcode.run_script_from_command(g)
        rel = self._save(name, seqs, data)
        self.gcode.respond_info('Saved %s. Open the Analysis page (Console graphs) for the picture.' % rel)

    # ---- commands ----
    def cmd_SHAPER_GRAPHS(self, gcmd):
        th = gcmd.get_int('TOOLHEAD', 0, minval=0, maxval=1)
        p = 'T1 ' if th == 1 else ''
        self._run(gcmd, 'Input shaper X/Y' + (' T1' if th == 1 else ''), [(p + 'X axis', BLUE, 'x'), (p + 'Y axis', GREEN, 'y')], th)

    def cmd_BELT_GRAPH(self, gcmd):
        self._run(gcmd, 'Belt check A/B', [('A belt', BLUE, '1,1'), ('B belt', GREEN, '1,-1')], 0)


def load_config(config):
    return RavenGraphs(config)

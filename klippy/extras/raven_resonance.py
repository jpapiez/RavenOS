# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Q342 (design-q342 §7): GENERATE_RESONANCES / OSCILLATE, the usual names
# and parameters (our own code). The toolhead shakes so resonances can be HEARD and FELT,
# no accelerometer needed. The shake itself is Klipper's own resonance test mover (klippy/extras/resonance_tester.py,
# GPL-3.0, Dmitry Butyugin): only the pulse list comes from here.
#
#   [raven_resonance]        (no options; ACCEL_PER_HZ / HZ_PER_SEC defaults come from [resonance_tester] if set)
#   OSCILLATE AXIS= FREQ= TIME=                                   one frequency for TIME s (at most 60 s)
#   GENERATE_RESONANCES AXIS= FREQ_START= FREQ_END= [HZ_PER_SEC=] a sweep through the range (at most 300 s)
#   both: [ACCEL_PER_HZ=] [POINT=x,y] (default: the middle of the bed) [INPUT_SHAPING=0]
#   AXIS: x, y, z, a (= 1,1), b (= 1,-1) or a direction "dx,dy[,dz]"
# Needs X and Y homed; never during a print; 1 to 200 Hz.
import math

MIN_FREQ = 1.
MAX_FREQ = 200.
MAX_OSCILLATE = 60.
MAX_SWEEP = 300.
ALIASES = {'a': '1,1', 'b': '1,-1'}


def pulses(freq_start, freq_end, accel_per_hz, hz_per_sec=None, duration=None):
    """[(end time, accel, freq)]: a pulse pair per period, accel = accel_per_hz x freq. A sweep raises the frequency by
    hz_per_sec every second; with duration set the frequency stays at freq_start for that long."""
    out = []
    t = 0.
    sign = 1.
    freq = freq_start
    while True:
        if duration is None and freq > freq_end + 1e-6:
            break
        if duration is not None and t >= duration - 1e-9:
            break
        quarter = .25 / freq
        accel = accel_per_hz * freq
        # accelerate one way for a quarter period, then the other way: the head swings round its start point
        t += quarter
        out.append((t, sign * accel, freq))
        t += quarter
        out.append((t, -sign * accel, freq))
        sign = -sign
        if duration is None:
            freq += 2. * quarter * hz_per_sec
    return out


def sweep_seconds(freq_start, freq_end, hz_per_sec):
    return (freq_end - freq_start) / hz_per_sec


class RavenResonance:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.config = config
        rt = config.getsection('resonance_tester') if config.has_section('resonance_tester') else None
        self.accel_per_hz = rt.getfloat('accel_per_hz', 60., above=0., note_valid=False) if rt else 60.
        self.hz_per_sec = rt.getfloat('hz_per_sec', 1., above=0., note_valid=False) if rt else 1.
        self.executor = None
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('OSCILLATE', self.cmd_OSCILLATE,
                               desc="Shake AXIS at FREQ Hz for TIME s to hear/feel a resonance [POINT=x,y ACCEL_PER_HZ=]")
        gcode.register_command('GENERATE_RESONANCES', self.cmd_GENERATE_RESONANCES,
                               desc="Shake AXIS from FREQ_START to FREQ_END Hz [HZ_PER_SEC= POINT=x,y ACCEL_PER_HZ=]")

    def _klipper(self, gcmd):
        try:
            from . import resonance_tester
        except ImportError:
            raise gcmd.error('This Klipper has no resonance_tester module')
        if not hasattr(resonance_tester, 'ResonanceTestExecutor'):
            raise gcmd.error('This Klipper is too old for GENERATE_RESONANCES / OSCILLATE: update Klipper')
        if self.executor is None:
            self.executor = resonance_tester.ResonanceTestExecutor(self.config)
        return resonance_tester

    def _prepare(self, gcmd, what):
        rt = self._klipper(gcmd)
        raw = gcmd.get('AXIS', None)
        if raw is None:
            raise gcmd.error('%s: give AXIS= (x, y, z, a, b or a direction like 1,1)' % what)
        axis = rt._parse_axis(gcmd, ALIASES.get(raw.strip().lower(), raw))
        ps = self.printer.lookup_object('print_stats', None)
        now = self.printer.get_reactor().monotonic()
        if ps is not None and ps.get_status(now)['state'] in ('printing', 'paused'):
            raise gcmd.error('%s: not during a print' % what)
        toolhead = self.printer.lookup_object('toolhead')
        st = toolhead.get_status(now)
        homed = st['homed_axes']
        if 'x' not in homed or 'y' not in homed or (axis.get_dir()[2] and 'z' not in homed):
            # never "home first": home, then carry on (user 2026-12-14)
            self.printer.lookup_object('gcode').run_script_from_command('G28\n_RAVEN_Z_HOMED')
            st = toolhead.get_status(self.printer.get_reactor().monotonic())
        lo, hi = st['axis_minimum'], st['axis_maximum']
        point = gcmd.get('POINT', None)
        if point:
            try:
                x, y = [float(v) for v in point.split(',')[:2]]
            except ValueError:
                raise gcmd.error('%s: POINT=x,y, e.g. POINT=150,150' % what)
        else:
            x, y = (lo[0] + hi[0]) / 2., (lo[1] + hi[1]) / 2.
        if not (lo[0] <= x <= hi[0] and lo[1] <= y <= hi[1]):
            raise gcmd.error('%s: POINT %.1f,%.1f is outside the bed' % (what, x, y))
        accel_per_hz = gcmd.get_float('ACCEL_PER_HZ', self.accel_per_hz, above=0.)
        return axis, (x, y), accel_per_hz

    def _go(self, gcmd, axis, point, seq):
        toolhead = self.printer.lookup_object('toolhead')
        # machine coordinates, so a G-code offset can't push the point off the bed
        toolhead.manual_move([point[0], point[1], None], 100.)
        toolhead.wait_moves()
        gcmd.respond_info('Shaking %s at X %.1f Y %.1f' % (axis.get_name(), point[0], point[1]))
        self.executor.run_test(seq, axis, gcmd)
        toolhead.wait_moves()
        gcmd.respond_info('Shaking %s done' % axis.get_name())

    def cmd_OSCILLATE(self, gcmd):
        axis, point, aph = self._prepare(gcmd, 'OSCILLATE')
        freq = gcmd.get_float('FREQ', minval=MIN_FREQ, maxval=MAX_FREQ)
        secs = gcmd.get_float('TIME', minval=.1, maxval=MAX_OSCILLATE)
        self._go(gcmd, axis, point, pulses(freq, freq, aph, duration=secs))

    def cmd_GENERATE_RESONANCES(self, gcmd):
        axis, point, aph = self._prepare(gcmd, 'GENERATE_RESONANCES')
        start = gcmd.get_float('FREQ_START', 5., minval=MIN_FREQ, maxval=MAX_FREQ)
        end = gcmd.get_float('FREQ_END', 135., minval=start, maxval=MAX_FREQ)
        hps = gcmd.get_float('HZ_PER_SEC', self.hz_per_sec, above=0., maxval=5.)
        if sweep_seconds(start, end, hps) > MAX_SWEEP:
            raise gcmd.error('GENERATE_RESONANCES: %.0f s from %.0f to %.0f Hz at %.1f Hz/s, at most %.0f s: raise HZ_PER_SEC '
                             'or narrow the range' % (sweep_seconds(start, end, hps), start, end, hps, MAX_SWEEP))
        self._go(gcmd, axis, point, pulses(start, end, aph, hz_per_sec=hps))


def load_config(config):
    return RavenResonance(config)

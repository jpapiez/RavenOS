# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Heat soak with an on/off switch (macros/heat-soak.cfg). Mainsail and KlipperScreen show [output_pin heat_soak] as a
# switch; there is no real pin behind it. Its position is kept in [save_variables] until the user changes it. Never
# changed = on when printer.cfg sets bed_heat_soak_time or a Beacon has the adaptive heat soak on, else off.
#
#   [raven_heat_soak]        (no options; must come before [output_pin heat_soak])
#   [output_pin heat_soak]   (no options)
#
#   SET_PIN PIN=heat_soak VALUE=0|1   the switch. Works at once, also while START_PRINT runs; off ends a running soak
#   RAVEN_HEAT_SOAK TIME=<s>          waits TIME when the switch is on
#   RAVEN_HEAT_SOAK_RESET             forgets the saved position
#   BEACON_WAIT_FOR_PRINTER_HEAT_SOAK the adaptive heat soak, below
#
# Adaptive heat soak (RavenOS-Configurator/docs/design-adaptive-heat-soak.md, Q267-Q272). Our own method
# code or training data: the nozzle waits over the bed and the Beacon measures how fast the bed still moves and how quickly
# that slows down on this printer. From that it predicts how much the bed will still move during the first layer, and the
# soak ends once that fits the layer quality's allowance for 2 min in a row. When the slowing down can't be
# measured cleanly, the bed is taken to keep its present speed: the safe side. Calibrations use RATE=<nm/s> instead: the
# bed only has to be steady. Plain Python, no numpy.
import logging
import math
import re
import time
from collections import deque

SWITCH = 'output_pin heat_soak'
SAVED = 'heat_soak'
# What the screens send. Anything else waits its turn as usual.
DIRECT = re.compile(r'\s*(?:SET_PIN\s+PIN=heat_soak\s+VALUE=([01])(?:\.0*)?|USE_NO_HEATSOAK)\s*', re.I)


class Switch:
    def __init__(self):
        self.on = False

    def get_status(self, eventtime):
        return {'value': 1. if self.on else 0.}


def left_text(seconds):
    if seconds > 60:
        return '%d min' % math.ceil(seconds / 60.)
    return '%d s' % (math.ceil(seconds / 10.) * 10)


# ------------------------------------------------------------------------------------------------ adaptive: the maths
# µm the bed may still move during the first layer, per layer quality 1 rough ... 5 maximum
ALLOWED_UM = (150., 100., 50., 20., 10.)
QUALITY_NAMES = ('rough', 'draft', 'normal', 'high', 'maximum')
LEAD_IN = 120.          # s between the soak and the first layer (true zero, scan, nozzle heating, priming)
WARM_UP = 2.            # s of Beacon samples thrown away at the start of the stream


def line(pts):
    """Least squares straight line through (t, v): (slope, intercept at mean t, mean t, r²)."""
    n = len(pts)
    mt = sum(p[0] for p in pts) / n
    mv = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mt) ** 2 for p in pts)
    sxy = sum((p[0] - mt) * (p[1] - mv) for p in pts)
    syy = sum((p[1] - mv) ** 2 for p in pts)
    slope = sxy / sxx if sxx > 0 else 0.
    r2 = sxy * sxy / (sxx * syy) if sxx > 0 and syy > 0 else 0.
    return slope, mv, mt, r2


def still_to_come(rate, tau, period):
    """Movement over `period` s for a bed moving at `rate` that slows down with settling time `tau` (None = never)."""
    if tau is None:
        return rate * period
    return rate * tau * (1. - math.exp(-period / tau))


class Settle:
    """Bed movement from 1 s Beacon means (mm): the speed now, how fast it slows down, the movement still to come.

    Feed it with add(t, z); call check(t) every STEP s. Speeds are in nm/s, movements in µm."""
    WINDOW = 300.       # s of means for the speed now
    PARTS = 5           # the window cut into parts: how much their speeds differ = how sure the speed is
    STEP = 10.          # s between checks
    HISTORY = 900.      # s of speeds the settling time is taken from
    RECENT = 300.       # ... and from only the last part of it (a second, slower settling shows there first)
    HOLD = 120.         # s the result must hold
    MIN_FIT = 20        # speeds needed for a settling time
    MIN_R2 = .7         # how well they must lie on the curve
    K = 1.              # speed used = measured speed + K × its uncertainty (tried on made-up curves: with TAU_MARGIN 2,
                        # K 1 kept the bed under 97 % of the allowance in every case, K 2 only waited longer)
    TAU_MARGIN = 2.     # the settling time used is twice the measured one: a slower part (the frame under the bed)
                        # hides under a faster one and makes it look shorter than it is

    def __init__(self, allowed=None, period=None, rate_limit=None):
        self.allowed = allowed          # µm still to come allowed (quality), or
        self.period = period            # s protected after the soak
        self.rate_limit = rate_limit    # nm/s (calibrations)
        self.points = deque()
        self.rates = deque()
        self.tau = None
        self.first = None
        self.held_since = None
        self.progress = 0.
        self.state = None

    def add(self, t, z):
        self.points.append((t, z))
        while self.points and self.points[0][0] < t - self.WINDOW - 5.:
            self.points.popleft()

    def _speed(self, now):
        win = [p for p in self.points if p[0] >= now - self.WINDOW]
        if len(win) < self.WINDOW * .5 or win[-1][0] - win[0][0] < self.WINDOW * .9:
            return None
        rate = line(win)[0] * 1e6
        t0 = win[0][0]
        size = (win[-1][0] - t0) / self.PARTS
        parts = []
        for i in range(self.PARTS):
            part = [p for p in win if t0 + i * size <= p[0] < t0 + (i + 1) * size + (1e-9 if i == self.PARTS - 1 else 0)]
            if len(part) < 10:
                return None
            parts.append(line(part)[0] * 1e6)
        mean = sum(parts) / len(parts)
        spread = math.sqrt(sum((p - mean) ** 2 for p in parts) / (len(parts) - 1))
        return rate, spread / math.sqrt(self.PARTS)

    def _fit_tau(self, now, span, sign):
        pts = [(t, math.log(abs(r))) for t, r, s in self.rates
               if t >= now - span and r * sign > 3 * s and abs(r) > 0]
        if len(pts) < self.MIN_FIT or pts[-1][0] - pts[0][0] < span * .5:
            return 'few'
        k, _, _, r2 = line(pts)
        if k >= 0:
            return 'rising'
        if r2 < self.MIN_R2:
            return 'few'
        return -1. / k

    def check(self, now):
        sp = self._speed(now)
        if sp is None:
            return None
        rate, sigma = sp
        self.rates.append((now, rate, sigma))
        while self.rates and self.rates[0][0] < now - self.HISTORY:
            self.rates.popleft()
        sign = 1. if rate >= 0 else -1.
        fits = [self._fit_tau(now, span, sign) for span in (self.HISTORY, self.RECENT)]
        if 'rising' in fits:
            self.tau = None
        else:
            taus = [f for f in fits if f != 'few']
            if taus:
                self.tau = max(taus) * self.TAU_MARGIN
        speed = abs(rate) + self.K * sigma
        old = [r for r in self.rates if r[0] <= now - self.RECENT]
        rising = bool(old) and abs(rate) > abs(old[-1][1]) + 2 * max(sigma, old[-1][2])
        if self.rate_limit is not None:
            value, target = speed, self.rate_limit
        else:
            value, target = still_to_come(speed, self.tau, self.period) / 1000., self.allowed
        ok = value <= target and not rising
        if not ok:
            self.held_since = None
        elif self.held_since is None:
            self.held_since = now
        held = 0. if self.held_since is None else now - self.held_since
        done = held >= self.HOLD - 1e-6
        if self.first is None:
            self.first = max(value, target * 1.0001)
        p = math.log(self.first / max(value, 1e-9)) / math.log(self.first / target)
        p = .95 * min(1., max(0., p))
        if ok:
            p = max(p, .95) + .05 * min(1., held / self.HOLD)
        self.progress = max(self.progress, min(p, 1.))
        self.state = {'rate': rate, 'sigma': sigma, 'tau': self.tau, 'value': value, 'target': target,
                      'ok': ok, 'rising': rising, 'held': held, 'done': done, 'progress': self.progress}
        return self.state


class RavenHeatSoak:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        if not config.has_section(SWITCH):
            raise config.error("[raven_heat_soak] needs [%s]" % SWITCH)
        # The switch takes the section's place, so Klipper's own output_pin (which needs a pin) isn't loaded for it.
        config.getsection(SWITCH).getboolean('pwm', False)
        self.switch = Switch()
        self.printer.add_object(SWITCH, self.switch)
        self.left = 0.
        self.ready = False
        self.gcode.register_mux_command('SET_PIN', 'PIN', SAVED, self.cmd_SET_PIN, desc="Set the value of an output pin")
        self.gcode.register_command('RAVEN_HEAT_SOAK', self.cmd_RAVEN_HEAT_SOAK,
                                    desc="Wait TIME seconds when the heat soak switch is on")
        self.gcode.register_command('RAVEN_HEAT_SOAK_RESET', self.cmd_RAVEN_HEAT_SOAK_RESET,
                                    desc="Forget the heat soak switch's saved position")
        self.gcode.register_command('BEACON_WAIT_FOR_PRINTER_HEAT_SOAK', self.cmd_BEACON_WAIT_FOR_PRINTER_HEAT_SOAK,
                                    desc="Adaptive heat soak when the switch is on: the Beacon watches the bed until it has "
                                         "settled enough for the first layer. [LAYER_QUALITY=1-5] "
                                         "[MAXIMUM_FIRST_LAYER_DURATION=<s>] [MINIMUM_WAIT=<s>] [MAXIMUM_WAIT=<s>] [RATE=<nm/s>]")
        self.adaptive = None
        self.last = {'time': 0., 'end': ''}     # the last adaptive soak: s, and done / max_wait / switched_off
        # Klipper runs one script at a time, so a switch used during START_PRINT would only work after it.
        self.run_script = self.gcode.run_script
        self.gcode.run_script = self._run_script
        self.printer.register_event_handler('klippy:ready', self._ready)

    def get_status(self, eventtime):
        a = self.adaptive
        st = a.state if a is not None else None
        return {'enabled': self.switch.on, 'time_left': round(self.left), 'adaptive': a is not None,
                'progress': round(a.progress * 100., 1) if a is not None else 0.,
                'z_rate': round(st['rate'], 1) if st else None,
                'to_come': round(st['value'], 1) if st and a.rate_limit is None else None,
                'allowed': a.allowed if a is not None else None,
                'last_soak_time': round(self.last['time']), 'last_soak_end': self.last['end']}

    def _ready(self):
        saved = self.printer.lookup_object('save_variables').get_status(0)['variables'].get(SAVED)
        self.switch.on = self._default() if saved is None else bool(saved)
        self.ready = True

    def _default(self):
        s = self.printer.lookup_object('gcode_macro RavenOS').get_status(0)
        adaptive = (self.printer.lookup_object('beacon', None) is not None
                    and str(s.get('beacon_adaptive_heat_soak', False)).lower() == 'true')
        return float(s.get('bed_heat_soak_time') or 0) > 0 or adaptive

    def _run_script(self, script):
        m = DIRECT.fullmatch(script) if self.ready and not self.printer.is_shutdown() else None
        if m is None:
            return self.run_script(script)
        self._set(m.group(1) == '1')

    def _set(self, on):
        if on != self.switch.on:
            self.switch.on = on
            self.gcode.respond_info("Heat soak switched %s" % ("on" if on else "off"))
        self._save(on)

    def _save(self, value):
        # In its turn, never in the middle of another SAVE_VARIABLE
        def save(eventtime):
            try:
                self.run_script('SAVE_VARIABLE VARIABLE=%s VALUE=%s' % (SAVED, value))
            except Exception:
                logging.exception("raven_heat_soak: switch position not saved")
        self.reactor.register_callback(save)

    def cmd_SET_PIN(self, gcmd):
        self._set(gcmd.get_float('VALUE', minval=0., maxval=1.) >= 0.5)

    def cmd_RAVEN_HEAT_SOAK_RESET(self, gcmd):
        self.switch.on = self._default()
        self._save(None)

    def cmd_RAVEN_HEAT_SOAK(self, gcmd):
        seconds = gcmd.get_float('TIME', above=0.)
        if not self.switch.on:
            gcmd.respond_info("Heat soak off")
            return
        gcmd.respond_info("Heat soak on: %s. Switch it off to go on now" % left_text(seconds))
        self.printer.lookup_object('toolhead').get_last_move_time()
        now = self.reactor.monotonic()
        end = now + seconds
        shown = None
        try:
            while now < end and self.switch.on and not self.printer.is_shutdown():
                self.left = end - now
                text = left_text(self.left)
                if text != shown:
                    self.gcode.run_script_from_command('SET_DISPLAY_TEXT MSG="Heat soak: %s left"' % text)
                    shown = text
                now = self.reactor.pause(min(end, now + 0.5))
        finally:
            self.left = 0.
        if not self.printer.is_shutdown():
            self.gcode.run_script_from_command('SET_DISPLAY_TEXT')
            gcmd.respond_info("Heat soak done" if self.switch.on else "Heat soak ended, the print goes on")

    # -------------------------------------------------------------------------------------------- adaptive heat soak
    def cmd_BEACON_WAIT_FOR_PRINTER_HEAT_SOAK(self, gcmd):
        beacon = self.printer.lookup_object('beacon', None)
        if beacon is None:
            raise gcmd.error("The adaptive heat soak needs a Beacon")
        if getattr(beacon, 'model', None) is None:
            raise gcmd.error("Calibrate your Beacon first (BEACON_RAVENOS_CALIBRATE): the adaptive heat soak needs its model")
        v = self.printer.lookup_object('gcode_macro RavenOS').get_status(0)
        # _FORCE_THRESHOLD (older name) is our RATE, so calls with it keep working
        rate = gcmd.get_float('RATE', gcmd.get_float('_FORCE_THRESHOLD', None, minval=8.), minval=8.)
        quality = gcmd.get_int('LAYER_QUALITY', int(v.get('beacon_adaptive_heat_soak_layer_quality', 3)), minval=1, maxval=5)
        layer = gcmd.get_int('MAXIMUM_FIRST_LAYER_DURATION',
                             int(v.get('beacon_adaptive_heat_soak_maximum_first_layer_duration', 1800)), minval=0)
        layer = max(60, min(7200, layer))
        min_wait = gcmd.get_float('MINIMUM_WAIT', float(v.get('beacon_adaptive_heat_soak_min_wait', 0)), minval=0.)
        max_wait = gcmd.get_float('MAXIMUM_WAIT', float(v.get('beacon_adaptive_heat_soak_max_wait', 5400)), minval=0.)
        log = gcmd.get_int('LOG', 0, minval=0, maxval=1)
        if not self.switch.on:
            gcmd.respond_info("Heat soak off")
            return
        self.printer.lookup_object('toolhead').wait_moves()
        if rate:
            settle = Settle(rate_limit=rate)
            gcmd.respond_info("Heat soak on: waiting until the bed moves less than %.0f nm/s. Switch it off to go on now" % rate)
        else:
            settle = Settle(ALLOWED_UM[quality - 1], layer + LEAD_IN)
            gcmd.respond_info("Heat soak on: waiting until the bed moves at most %.0f µm during a first layer of up to %s "
                              "(quality %d, %s). Switch it off to go on now"
                              % (settle.allowed, duration(layer), quality, QUALITY_NAMES[quality - 1]))
        self.adaptive = settle
        self.last = {'time': 0., 'end': ''}
        try:
            self._adaptive(gcmd, beacon, settle, min_wait, max_wait, log)
        finally:
            self.adaptive = None
            if not self.printer.is_shutdown():
                self.gcode.run_script_from_command('SET_DISPLAY_TEXT')

    def _adaptive(self, gcmd, beacon, settle, min_wait, max_wait, log):
        means = deque()
        b = {'first': None, 'start': None, 'sum': 0., 'n': 0, 'bad': 0}

        def sample(sm):
            t = sm['time']
            if b['first'] is None:
                b['first'] = t
            # the first moments of a stream can be off
            if t - b['first'] < WARM_UP:
                return
            d = sm.get('dist')
            if d is None or math.isnan(d) or math.isinf(d):
                b['bad'] += 1
                return
            if b['start'] is None:
                b['start'] = t
            b['sum'] += d
            b['n'] += 1
            if t - b['start'] >= 1.:
                means.append(((b['start'] + t) / 2., b['sum'] / b['n']))
                b['start'], b['sum'], b['n'] = None, 0., 0

        out = None
        if log:
            name = '/tmp/raven-heat-soak-%s.csv' % time.strftime('%Y%m%d-%H%M%S')
            out = open(name, 'w')
            out.write('t,z,rate,sigma,tau,value,target,ok\n')
            gcmd.respond_info("Heat soak: logging to %s" % name)
        shown = None
        t0 = last = next_check = next_say = None
        heard = self.reactor.monotonic()
        try:
            with beacon.streaming_session(sample):
                while True:
                    now = self.reactor.pause(self.reactor.monotonic() + .2)
                    if self.printer.is_shutdown():
                        raise gcmd.error("Heat soak: printer shut down")
                    if not self.switch.on:
                        self.last['end'] = 'switched_off'
                        gcmd.respond_info("Heat soak ended, the print goes on")
                        return
                    if means:
                        heard = now
                    elif now - heard > 10.:
                        raise gcmd.error("Heat soak: the Beacon sent no distances for 10 s (%d unreadable). Is the "
                                         "nozzle 2 mm over the bed?" % b['bad'])
                    end = None
                    while means and end is None:
                        t, z = means.popleft()
                        if t0 is None:
                            t0, next_check, next_say = t, t + settle.STEP, t + 60.
                        last = t
                        settle.add(t, z)
                        st = None
                        if t >= next_check:
                            next_check += settle.STEP
                            st = settle.check(t)
                        if out:
                            out.write('%.2f,%.7f' % (t - t0, z) + (',%.3f,%.3f,%s,%.3f,%.3f,%d\n' % (
                                st['rate'], st['sigma'], '' if st['tau'] is None else '%.0f' % st['tau'], st['value'],
                                st['target'], st['ok']) if st else ',,,,,,\n'))
                        # checked after every 1 s mean, so the soak ends on the right one
                        elapsed = t - t0
                        if settle.state is not None and settle.state['done'] and elapsed >= min_wait:
                            end = 'done'
                        elif elapsed >= max_wait:
                            end = 'max_wait'
                    if t0 is None:
                        continue
                    elapsed = last - t0
                    self.last['time'] = elapsed
                    st = settle.state
                    if end == 'done':
                        self.last['end'] = end
                        gcmd.respond_info("Heat soak done after %s: %s" % (duration(elapsed), self._where(settle)))
                        return
                    if end == 'max_wait':
                        self.last['end'] = end
                        gcmd.respond_info("Heat soak: the maximum wait of %s is over, the print goes on. %s"
                                          % (duration(max_wait), self._where(settle) if st else "Not measured yet"))
                        return
                    if st is None:
                        settle.progress = max(settle.progress, .05 * min(1., elapsed / settle.WINDOW))
                    pct = '%d %%' % (settle.progress * 100.)
                    if pct != shown:
                        self.gcode.run_script_from_command('SET_DISPLAY_TEXT MSG="Heat soak: %s"' % pct)
                        shown = pct
                    if st is not None and last >= next_say:
                        next_say += 60.
                        gcmd.respond_info("Heat soak %s after %s: %s" % (pct, duration(elapsed), self._where(settle)))
        finally:
            if out:
                out.close()

    def _where(self, settle):
        st = settle.state
        if settle.rate_limit is not None:
            return "bed moving %.0f nm/s (limit %.0f)" % (abs(st['rate']), settle.rate_limit)
        return "bed moving %.0f nm/s, %.0f µm still to come during the first layer (allowed %.0f)" % (
            abs(st['rate']), st['value'], settle.allowed)


def duration(seconds):
    seconds = int(round(seconds))
    if seconds >= 3600:
        return '%d h %d min' % (seconds // 3600, seconds % 3600 // 60)
    if seconds >= 60:
        return '%d min' % round(seconds / 60.)
    return '%d s' % seconds


def load_config(config):
    return RavenHeatSoak(config)

# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Performance mode as a switch in Mainsail's Miscellaneous panel (RavenOS-Configurator/docs/design-performance-mode.md §4b,
# Q500-Q502). Mainsail and KlipperScreen show [output_pin performance_mode] as a switch; there is no real pin behind it.
# One switch moves the whole set between the printer maker's normal and performance values, live, no restart:
# motor current and driver values (TBL / TOFF / HEND / HSTRT), speed limits, square corner velocity, Z limits and the
# macros' travel speed. The app writes both sets into RavenOS.cfg:
#
#   [raven_performance]               (must come before [output_pin performance_mode])
#   mode: performance                 the app's choice (normal|performance)
#   normal_max_velocity: 300          and normal_max_accel, normal_max_z_velocity, normal_max_z_accel,
#   ...                               normal_square_corner_velocity, normal_travel_speed, normal_travel_accel;
#   performance_max_velocity: 800     the same with performance_ (each one optional: missing = not switched)
#   normal_stepper_x: 1.1, 1, 3, 0, 0        current, TBL, TOFF, HEND, HSTRT; only the current = Klipper's
#   performance_stepper_x: 1.6, 2, 3, 0, 6   defaults for that driver
#   [output_pin performance_mode]     (no options)
#
#   SET_PIN PIN=performance_mode VALUE=0|1   the switch (what Mainsail sends): opens a Switch / Cancel box (Q505)
#   PERFORMANCE_MODE_ON / PERFORMANCE_MODE_OFF   switch at once, no box (typed on purpose)
#   RAVEN_PERFORMANCE_RESET           forgets the saved position: the app's choice counts again at the next start
#
# - Refused while a print runs or is paused (the switch stays).
# - Quiet console: current and driver values go straight to Klipper's TMC helpers, so there are no "Run Current"
#   replies; one plain line says what changed.
# - Flipping the switch in Mainsail changes nothing yet: the switch shows the new position and a box asks Switch /
#   Cancel. Cancel flips it back. Mainsail's close X tells Klipper nothing, so an unanswered box flips the switch back
#   after CONFIRM_WAIT seconds (Switch in the still-open box works after that too).
# - A value the user changed by hand (printer.cfg, or the motor in the app) keeps their value in both modes: only what
#   Klipper started with exactly as the app wrote it for the starting mode is switched.
# - TMC Autotune motors keep their start-up tuning (Autotune only tunes at Klipper start); their current still switches.
# - Remembered in [save_variables] and put back at Klipper start. Last one used wins (Q501): the app's save calls
#   RAVEN_PERFORMANCE_RESET before it restarts Klipper, and a changed `mode:` beats the saved position too.
import logging

SWITCH = 'output_pin performance_mode'
SAVED = 'performance_mode'
SAVED_APP = 'performance_mode_app'
MODES = ('normal', 'performance')
LIMITS = ('max_velocity', 'max_accel', 'max_z_velocity', 'max_z_accel', 'square_corner_velocity')
TRAVEL = ('travel_speed', 'travel_accel')
FIELDS = ('tbl', 'toff', 'hend', 'hstrt')
# Klipper's own defaults per driver (its tmc*.py), for a mode without fixed values: (TBL, TOFF, HEND, HSTRT)
KLIPPER_DEFAULTS = {
    'tmc2130': (1, 4, 7, 0), 'tmc2208': (2, 3, 0, 5), 'tmc2209': (2, 3, 0, 5),
    'tmc2240': (2, 3, 2, 5), 'tmc5160': (2, 3, 2, 5), 'tmc2660': (2, 4, 3, 3),
}
SAME = 0.005
CONFIRM_WAIT = 30.


class Switch:
    def __init__(self):
        self.on = False
        self.shown = None       # the position the switch shows while the box is open (None = where it really is)

    def get_status(self, eventtime):
        on = self.on if self.shown is None else self.shown
        return {'value': 1. if on else 0.}


def parse_motor(text):
    """'1.6, 2, 3, 0, 6' → (1.6, (2, 3, 0, 6)); '1.1' → (1.1, None). Raises ValueError."""
    parts = [p.strip() for p in text.split(',') if p.strip()]
    if len(parts) not in (1, 5):
        raise ValueError("needs the current, or the current and TBL, TOFF, HEND, HSTRT")
    current = float(parts[0])
    if current <= 0.:
        raise ValueError("the current must be above 0")
    if len(parts) == 1:
        return current, None
    regs = tuple(int(p) for p in parts[1:])
    for name, v, lo, hi in zip(FIELDS, regs, (0, 1, 0, 0), (3, 15, 15, 7)):
        if not lo <= v <= hi:
            raise ValueError("%s %d is outside %d-%d" % (name.upper(), v, lo, hi))
    return current, regs


def start_mode(app_mode, saved, saved_app):
    """The mode to use at Klipper start: the saved position, unless the app's choice is newer (Q501)."""
    if saved is None or saved_app is None or saved_app != MODES.index(app_mode):
        return app_mode
    return MODES[1] if saved else MODES[0]


def same(a, b):
    return a is not None and b is not None and abs(float(a) - float(b)) < SAME


class RavenPerformance:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        if not config.has_section(SWITCH):
            raise config.error("[raven_performance] needs [%s]" % SWITCH)
        # The switch takes the section's place, so Klipper's own output_pin (which needs a pin) isn't loaded for it.
        config.getsection(SWITCH).getboolean('pwm', False)
        self.switch = Switch()
        self.printer.add_object(SWITCH, self.switch)
        self.app_mode = config.getchoice('mode', {m: m for m in MODES})
        self.sets = {m: self._read_set(config, m) for m in MODES}
        self.left_out = []
        self._check_started(config)
        self.switch.on = self.app_mode == MODES[1]
        self.gcode.register_mux_command('SET_PIN', 'PIN', SAVED, self.cmd_SET_PIN, desc="Set the value of an output pin")
        self.gcode.register_command('PERFORMANCE_MODE_ON', self.cmd_ON, desc="Switch performance mode on")
        self.gcode.register_command('PERFORMANCE_MODE_OFF', self.cmd_OFF, desc="Switch performance mode off")
        self.gcode.register_command('_PERFORMANCE_MODE_CONFIRM', self.cmd_CONFIRM,
                                    desc="The Switch button of the performance mode box")
        self.gcode.register_command('_PERFORMANCE_MODE_CANCEL', self.cmd_CANCEL,
                                    desc="The Cancel button of the performance mode box")
        self.asked = None       # the position asked for in the open box
        self.unshow_timer = None
        self.gcode.register_command('RAVEN_PERFORMANCE_RESET', self.cmd_RESET,
                                    desc="Forget the performance switch's saved position (the app's choice counts again)")
        self.printer.register_event_handler('klippy:ready', self._ready)

    # -------------------------------------------------------------------------------------------- the two sets
    def _read_set(self, config, mode):
        s = {'limits': {}, 'travel': {}, 'motors': {}}
        for k in LIMITS:
            v = config.getfloat('%s_%s' % (mode, k), None, minval=0.)
            if v is not None:
                s['limits'][k] = v
        for k in TRAVEL:
            v = config.getfloat('%s_%s' % (mode, k), None, above=0.)
            if v is not None:
                s['travel'][k] = v
        pre = mode + '_'
        for opt in config.get_prefix_options(pre):
            name = opt[len(pre):]
            if name in LIMITS or name in TRAVEL:
                continue
            try:
                s['motors'][name] = parse_motor(config.get(opt))
            except ValueError as e:
                raise config.error("[raven_performance] %s: %s" % (opt, e))
        return s

    def _check_started(self, config):
        """Leave out what doesn't match what Klipper starts with (the user changed it by hand)."""
        start = self.sets[self.app_mode]
        other = self.sets[MODES[1 - MODES.index(self.app_mode)]]
        pc = config.getsection('printer')
        for k in list(start['limits']):
            got = pc.getfloat(k, None, note_valid=False)
            if k == 'square_corner_velocity' and got is None:
                got = 5.
            if not same(got, start['limits'][k]):
                self._leave_out(start['limits'], other['limits'], k, "printer %s" % k)
        for k in list(other['limits']):
            if k not in start['limits']:
                del other['limits'][k]
        mc = config.getsection('gcode_macro RavenOS') if config.has_section('gcode_macro RavenOS') else None
        for k in list(start['travel']):
            got = mc.getfloat('variable_macro_%s' % k, None, note_valid=False) if mc else None
            if not same(got, start['travel'][k]):
                self._leave_out(start['travel'], other['travel'], k, "macro_%s" % k)
        for k in list(other['travel']):
            if k not in start['travel']:
                del other['travel'][k]
        self.drivers = {}
        for name in list(start['motors']):
            sec = next((t for t in KLIPPER_DEFAULTS if config.has_section('%s %s' % (t, name))), None)
            if sec is None or name not in other['motors']:
                self._leave_out(start['motors'], other['motors'], name, name)
                continue
            dc = config.getsection('%s %s' % (sec, name))
            current, regs = start['motors'][name]
            got = tuple(dc.getint('driver_%s' % f.upper(), None, note_valid=False) for f in FIELDS)
            want = regs if regs is not None else (None,) * 4
            if not same(dc.getfloat('run_current', None, note_valid=False), current) or got != want:
                self._leave_out(start['motors'], other['motors'], name, name)
                continue
            self.drivers[name] = sec
        for name in list(other['motors']):
            if name not in start['motors']:
                del other['motors'][name]

    def _leave_out(self, a, b, key, label):
        a.pop(key, None)
        b.pop(key, None)
        self.left_out.append(label)

    # -------------------------------------------------------------------------------------------- switching
    def get_status(self, eventtime):
        return {'mode': MODES[1] if self.switch.on else MODES[0], 'app_mode': self.app_mode,
                'motors': sorted(self.sets[MODES[0]]['motors']), 'left_out': list(self.left_out)}

    def _ready(self):
        sv = self.printer.lookup_object('save_variables').get_status(0)['variables']
        mode = start_mode(self.app_mode, sv.get(SAVED), sv.get(SAVED_APP))
        if mode != self.app_mode:
            self.reactor.register_callback(lambda e: self._start_apply(mode))
        else:
            self._save(mode)
        if self.left_out:
            logging.info("raven_performance: changed by hand, not switched: %s", ", ".join(self.left_out))

    def _start_apply(self, mode):
        try:
            self._apply(mode, self.gcode.run_script)
            self.gcode.respond_info("%s (as last switched)" % self.describe(mode))
        except Exception:
            logging.exception("raven_performance: saved position not applied")

    def _printing(self):
        ps = self.printer.lookup_object('print_stats', None)
        return ps is not None and ps.get_status(self.reactor.monotonic()).get('state') in ('printing', 'paused')

    def _set(self, gcmd, on):
        mode = MODES[1] if on else MODES[0]
        if on == self.switch.on:
            gcmd.respond_info("Performance mode is already %s" % ("on" if on else "off"))
            return
        if self._printing():
            raise gcmd.error("Performance mode can't be switched while printing")
        self._apply(mode, self.gcode.run_script_from_command)
        msg = self.describe(mode)
        if self.left_out:
            msg += " (changed by hand, kept as they are: %s)" % ", ".join(self.left_out)
        gcmd.respond_info(msg)

    def _apply(self, mode, run):
        """Switch to `mode`. `run` runs G-code: run_script_from_command inside a command, run_script outside."""
        s = self.sets[mode]
        toolhead = self.printer.lookup_object('toolhead')
        motors = []
        for name, (current, regs) in sorted(s['motors'].items()):
            helper = self._helper(name)
            if helper is not None and current > helper.current_helper.get_current()[-1]:
                raise self.printer.command_error("%s: %.2f A is above what its driver allows" % (name, current))
            tuned = self.printer.lookup_object('autotune_tmc %s' % name, None) is not None
            values = None if tuned else (regs if regs is not None else KLIPPER_DEFAULTS[self.drivers[name]])
            motors.append((name, current, values, helper))
        for name, current, values, helper in motors:
            if helper is None:
                # Not Klipper's usual TMC helper: the console commands (these print Klipper's replies)
                run('SET_TMC_CURRENT STEPPER=%s CURRENT=%.3f' % (name, current))
                for f, v in zip(FIELDS, values or ()):
                    run('SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d' % (name, f, v))
                continue
            # What SET_TMC_CURRENT / SET_TMC_FIELD do, without their replies
            ch = helper.current_helper
            print_time = toolhead.get_last_move_time()
            # (run, hold, asked hold, max); older Klipper: (run, hold, max). Keep the hold current as it is.
            now = ch.get_current()
            ch.set_current(current, now[2] if len(now) >= 4 else now[1], print_time)
            for f, v in zip(FIELDS, values or ()):
                reg = helper.fields.lookup_register(f, None)
                if reg is not None:
                    helper.mcu_tmc.set_register(reg, helper.fields.set_field(f, v), print_time)
        lim = s['limits']
        if any(k in lim for k in ('max_velocity', 'max_accel', 'square_corner_velocity')):
            toolhead.set_max_velocities(lim.get('max_velocity'), lim.get('max_accel'),
                                        lim.get('square_corner_velocity'), None)
        kin = toolhead.get_kinematics()
        # Klipper has no command for the Z limits; every kinematics we write keeps them under these names.
        for k in ('max_z_velocity', 'max_z_accel'):
            if k in lim and hasattr(kin, k):
                setattr(kin, k, lim[k])
        idex = self.printer.lookup_object('dual_carriage', None) is not None
        for k, v in s['travel'].items():
            run('SET_GCODE_VARIABLE MACRO=RavenOS VARIABLE=macro_%s VALUE=%s' % (k, fmt(v)))
            if idex:
                run('SET_GCODE_VARIABLE MACRO=RavenOS VARIABLE=toolchange_%s VALUE=%s' % (k, fmt(v)))
        self.switch.on = mode == MODES[1]
        self._save(mode)

    def _helper(self, name):
        """Klipper's TMC command helper behind a driver (its get_status belongs to it), or None."""
        drv = self.printer.lookup_object('%s %s' % (self.drivers[name], name), None)
        h = getattr(getattr(drv, 'get_status', None), '__self__', None)
        if all(hasattr(h, a) for a in ('current_helper', 'mcu_tmc', 'fields')):
            return h
        return None

    def describe(self, mode):
        """One plain line: 'Performance mode off: motors 1.1 A, speed 300 mm/s, accel 3000'."""
        s = self.sets[mode]
        parts = []
        amps = sorted(set(round(c, 2) for c, _ in s['motors'].values()))
        if amps:
            parts.append("motors %s A" % (fmt(amps[0]) if len(amps) == 1 else "%s-%s" % (fmt(amps[0]), fmt(amps[-1]))))
        if 'max_velocity' in s['limits']:
            parts.append("speed %s mm/s" % fmt(s['limits']['max_velocity']))
        if 'max_accel' in s['limits']:
            parts.append("accel %s" % fmt(s['limits']['max_accel']))
        head = "Performance mode %s" % ("on" if mode == MODES[1] else "off")
        return head + (": " + ", ".join(parts) if parts else "")

    # -------------------------------------------------------------------------------------------- the box (Q505)
    def _ask(self, gcmd, on):
        mode = MODES[1] if on else MODES[0]
        self.asked = on
        self.switch.shown = on
        if self.unshow_timer is None:
            self.unshow_timer = self.reactor.register_timer(self._unshow)
        self.reactor.update_timer(self.unshow_timer, self.reactor.monotonic() + CONFIRM_WAIT)
        detail = self.describe(mode).split(': ', 1)
        raw = self.gcode.respond_raw
        raw('// action:prompt_begin Performance mode')
        raw('// action:prompt_text Switch performance mode %s?' % ("on" if on else "off"))
        if len(detail) > 1:
            raw('// action:prompt_text %s%s.' % (detail[1][0].upper(), detail[1][1:]))
        raw('// action:prompt_footer_button Cancel|_PERFORMANCE_MODE_CANCEL|secondary')
        raw('// action:prompt_footer_button Switch|_PERFORMANCE_MODE_CONFIRM|primary')
        raw('// action:prompt_show')

    def _unshow(self, eventtime):
        self.switch.shown = None
        return self.reactor.NEVER

    def _close_box(self):
        self.asked = None
        self.switch.shown = None
        if self.unshow_timer is not None:
            self.reactor.update_timer(self.unshow_timer, self.reactor.NEVER)
        self.gcode.respond_raw('// action:prompt_end')

    def cmd_CONFIRM(self, gcmd):
        on = self.asked
        self._close_box()
        if on is not None:
            self._set(gcmd, on)

    def cmd_CANCEL(self, gcmd):
        self._close_box()
        gcmd.respond_info("Performance mode stays %s" % ("on" if self.switch.on else "off"))

    def _save(self, mode):
        # In its turn, never in the middle of another SAVE_VARIABLE
        def save(eventtime):
            try:
                self.gcode.run_script('SAVE_VARIABLE VARIABLE=%s VALUE=%d' % (SAVED, MODES.index(mode)))
                self.gcode.run_script('SAVE_VARIABLE VARIABLE=%s VALUE=%d' % (SAVED_APP, MODES.index(self.app_mode)))
            except Exception:
                logging.exception("raven_performance: switch position not saved")
        self.reactor.register_callback(save)

    def cmd_SET_PIN(self, gcmd):
        on = gcmd.get_float('VALUE', minval=0., maxval=1.) >= 0.5
        if on == self.switch.on:
            if self.asked is not None:      # flipped back while the box was open = Cancel
                self.cmd_CANCEL(gcmd)
                return
            gcmd.respond_info("Performance mode is already %s" % ("on" if on else "off"))
            return
        if self._printing():
            raise gcmd.error("Performance mode can't be switched while printing")
        self._ask(gcmd, on)

    def cmd_ON(self, gcmd):
        self._set(gcmd, True)

    def cmd_OFF(self, gcmd):
        self._set(gcmd, False)

    def cmd_RESET(self, gcmd):
        def forget(eventtime):
            try:
                self.gcode.run_script('SAVE_VARIABLE VARIABLE=%s VALUE=None' % SAVED)
            except Exception:
                logging.exception("raven_performance: saved position not forgotten")
        self.reactor.register_callback(forget)
        gcmd.respond_info("Performance switch: the app's choice (%s) counts at the next start" % self.app_mode)


def fmt(v):
    return ('%d' % v) if float(v).is_integer() else ('%g' % v)


def load_config(config):
    return RavenPerformance(config)

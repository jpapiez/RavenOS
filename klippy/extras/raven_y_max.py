# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Q342 (design-q342 §3): INCREASE_Y_MAX / RESET_Y_MAX_ADJUSTMENT, the usual
# names (our own code). IDEX only: when the nozzle can't reach the VAOC camera, each
# INCREASE_Y_MAX raises [stepper_y] position_max by 1 mm, at most +10 mm over the Configurator's value (Q351 = 1).
# Q641 ("order must not matter"): the value goes into printer.cfg's own [stepper_y] position_max line (only the
# value changes, the line's own comment stays), with a comment line above it holding the value it came from and the +N.
# No position_max line there: one is added, and the reset takes it out again. An older RavenOS kept it in
# ravenos-calibration.cfg: that section goes, so only printer.cfg sets it. Klipper restarts by itself afterwards.
# A VAOC run doesn't overwrite this (Q341); RESET_Y_MAX_ADJUSTMENT puts the old value back.
#
#   [raven_y_max]            (no options)
#   INCREASE_Y_MAX           +1 mm, then a Klipper restart
#   RESET_Y_MAX_ADJUSTMENT   back to the Configurator's Y max, then a Klipper restart
#   status: base, adjustment, y_max
import os
import re

CAL_FILE = 'ravenos-calibration.cfg'
LIMIT = 10
SECTION = 'stepper_y'
MARK = '# INCREASE_Y_MAX: +'
# new: "+N mm over 543.650" (+ ", line added"); older RavenOS: "+N mm over the Configurator's 533.650" in the calibration file
MARK_RE = re.compile(r"^# INCREASE_Y_MAX: \+(\d+) mm over (?:the Configurator's )?([-\d.]+)(, line added)?")
AUTOSAVE = '#*# <---------------------- SAVE_CONFIG ---------------------->'


def _sections(lines):
    """[(name, start, end)] of every [section] in the lines; end = first line of the next section (or len)."""
    heads = [(i, l.strip()[1:-1].strip()) for i, l in enumerate(lines) if re.match(r'^\s*\[[^\]]+\]\s*(?:[#;].*)?$', l)]
    return [(name, i, heads[k + 1][0] if k + 1 < len(heads) else len(lines)) for k, (i, name) in enumerate(heads)]


def _split(cfg):
    """(own lines, SAVE_CONFIG tail text) of printer.cfg"""
    i = (cfg or '').find(AUTOSAVE)
    own, tail = (cfg, '') if i < 0 else (cfg[:i], cfg[i:])
    return own.rstrip().split('\n') if own.strip() else [], tail


def _num(v):
    """543.65, not 543.650: a reset gives the line back exactly as it was"""
    return ('%.3f' % v).rstrip('0').rstrip('.')


def _join(lines, tail):
    return '\n'.join(lines).rstrip('\n') + '\n' + ('\n' + tail if tail else '')


def read_adjustment(text):
    """(adjustment mm, value it came from, line added) from printer.cfg (or an older calibration file), (0, None, False) when none."""
    for l in (text or '').split('\n'):
        m = MARK_RE.match(l.strip())
        if m:
            return int(m.group(1)), float(m.group(2)), bool(m.group(3))
    return 0, None, False


_KEY = re.compile(r'^(\s*position_max\s*[:=]\s*)([^#;\s]*)(.*)$')


def _find(lines):
    """(section start, section end, index of the position_max line or None) of [stepper_y], or None"""
    for name, start, end in _sections(lines):
        if name == SECTION:
            i = next((n for n in range(start + 1, end) if _KEY.match(lines[n])), None)
            return start, end, i
    return None


def _drop_marks(lines):
    return [l for l in lines if not l.strip().startswith(MARK)]


def with_y_max(cfg, base, adjustment, added):
    """printer.cfg with [stepper_y] position_max = base + adjustment and the comment line above it."""
    lines, tail = _split(cfg)
    lines = _drop_marks(lines)
    mark = "%s%d mm over %s%s (RESET_Y_MAX_ADJUSTMENT puts it back)" % (MARK, adjustment, _num(base), ', line added' if added else '')
    value = _num(base + adjustment)
    f = _find(lines)
    if f is None:
        lines += ['', '[%s]' % SECTION, mark, 'position_max: %s' % value]
    elif f[2] is None:
        j = f[1]
        while j > f[0] + 1 and not lines[j - 1].strip():
            j -= 1
        lines[j:j] = [mark, 'position_max: %s' % value]
    else:
        i = f[2]
        lines[i] = _KEY.sub(lambda m: m.group(1) + value + m.group(3), lines[i])
        lines.insert(i, mark)
    return _join(lines, tail)


def without_adjustment(cfg):
    """printer.cfg with the old value back (or the added line out) and no comment line."""
    adj, base, added = read_adjustment(cfg)
    if base is None:
        return cfg
    lines, tail = _split(cfg)
    lines = _drop_marks(lines)
    f = _find(lines)
    if f is not None and f[2] is not None:
        if added:
            del lines[f[2]]
        else:
            lines[f[2]] = _KEY.sub(lambda m: m.group(1) + _num(base) + m.group(3), lines[f[2]])
    return _join(lines, tail)


def without_section(text):
    """An older calibration file without its [stepper_y] section and comment; every other line stays."""
    lines = (text or '').rstrip('\n').split('\n')
    for name, start, end in _sections(lines):
        if name == SECTION:
            s = start
            while s > 0 and lines[s - 1].startswith(MARK):
                s -= 1
            # its option lines and the blank lines after them; a comment there belongs to the next section and stays
            e = start + 1
            while e < end and lines[e].strip() and not lines[e].lstrip().startswith('#'):
                e += 1
            while e < end and not lines[e].strip():
                e += 1
            lines = lines[:s] + lines[e:]
            break
    out = '\n'.join(lines).rstrip('\n')
    return re.sub(r'\n{3,}', '\n\n', out) + '\n' if out.strip() else ''


def plan_increase(y_max, y_endstop, cfg, cal=None):
    """(new printer.cfg, new calibration file or None = unchanged, base, new adjustment) or raises ValueError."""
    adj, base, added = read_adjustment(cfg)
    new_cal = None
    if base is None:
        # an older RavenOS kept it in the calibration file: carry the count over, take that section out
        old_adj, old_base, _ = read_adjustment(cal)
        if old_base is not None:
            new_cal = without_section(cal)
            lines = _split(cfg)[0]
            f = _find(lines)
            if f is None or f[2] is None:
                adj, base, added = old_adj, old_base, True
            else:
                # printer.cfg has its own line: that value is the start, the old count doesn't carry over
                adj, base, added = 0, float(_KEY.match(lines[f[2]]).group(2)), False
    if base is None:
        lines = _split(cfg)[0]
        f = _find(lines)
        added = f is None or f[2] is None
        base = y_max if added else float(_KEY.match(lines[f[2]]).group(2))
    if y_endstop is not None and y_endstop >= y_max - 0.001:
        raise ValueError('Y homes at its max end (position_endstop = position_max): a bigger Y max would turn its '
                         'homing around. Move the camera spot or the Y endstop instead')
    if adj + 1 > LIMIT:
        raise ValueError('Y max is already +%d mm over %.3f, the most allowed (Q351). If the nozzle '
                         'still can\'t reach the camera, check the VAOC camera spot and the bed\'s Y size' % (adj, base))
    return with_y_max(cfg, base, adj + 1, added), new_cal, base, adj + 1


class RavenYMax:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.idex = config.has_section('dual_carriage')
        self.y_max = self.y_endstop = None
        if config.has_section(SECTION):
            y = config.getsection(SECTION)
            self.y_max = y.getfloat('position_max', None, note_valid=False)
            self.y_endstop = y.getfloat('position_endstop', None, note_valid=False)
        main = self.printer.get_start_args().get('config_file') or ''
        self.dir = os.path.dirname(main)
        self.main = main
        cfg_text = self._read(os.path.basename(main)) if main else None
        self.adjustment, self.base, _ = read_adjustment(cfg_text)
        if self.base is None:
            self.adjustment, self.base, _ = read_adjustment(self._read(CAL_FILE))
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('INCREASE_Y_MAX', self.cmd_INCREASE_Y_MAX,
                               desc="IDEX: Y max +1 mm when the nozzle can't reach the VAOC camera (at most +%d mm), "
                                    "then a Klipper restart" % LIMIT)
        gcode.register_command('RESET_Y_MAX_ADJUSTMENT', self.cmd_RESET_Y_MAX_ADJUSTMENT,
                               desc="IDEX: Y max back to the Configurator's value, then a Klipper restart")

    def _read(self, name):
        try:
            with open(os.path.join(self.dir, name)) as f:
                return f.read()
        except (IOError, OSError):
            return None

    def _write(self, name, text):
        path = os.path.join(self.dir, name)
        tmp = path + '.raven-tmp'
        with open(tmp, 'w') as f:
            f.write(text)
        os.rename(tmp, path)

    def _check(self, what):
        if not self.idex:
            raise self.printer.command_error('%s is for IDEX printers only' % what)
        if self.y_max is None:
            raise self.printer.command_error('%s: [stepper_y] has no position_max' % what)
        if not self.dir:
            raise self.printer.command_error('%s: the config folder is unknown' % what)
        ps = self.printer.lookup_object('print_stats', None)
        if ps is not None:
            state = ps.get_status(self.printer.get_reactor().monotonic())['state']
            if state in ('printing', 'paused'):
                raise self.printer.command_error('%s: not during a print' % what)

    def _restart(self, gcmd, msg):
        gcmd.respond_info('%s Klipper restarts now.' % msg)
        self.printer.lookup_object('gcode').run_script_from_command('RESTART')

    def cmd_INCREASE_Y_MAX(self, gcmd):
        self._check('INCREASE_Y_MAX')
        name = os.path.basename(self.main)
        cfg = self._read(name)
        if cfg is None:
            raise gcmd.error('INCREASE_Y_MAX: could not read %s' % name)
        try:
            text, cal, base, adj = plan_increase(self.y_max, self.y_endstop, cfg, self._read(CAL_FILE))
        except ValueError as e:
            raise gcmd.error('INCREASE_Y_MAX: %s' % e)
        try:
            self._write(name, text)
            if cal is not None:
                self._write(CAL_FILE, cal)
        except (IOError, OSError) as e:
            raise gcmd.error('INCREASE_Y_MAX: could not write %s: %s' % (name, e))
        self._restart(gcmd, 'Y max now %s mm (+%d over %s, in %s).' % (_num(base + adj), adj, _num(base), name))

    def cmd_RESET_Y_MAX_ADJUSTMENT(self, gcmd):
        self._check('RESET_Y_MAX_ADJUSTMENT')
        name = os.path.basename(self.main)
        cfg = self._read(name) or ''
        cal = self._read(CAL_FILE)
        adj, base, _ = read_adjustment(cfg)
        old_adj, old_base, _ = read_adjustment(cal)
        if not adj and not old_adj:
            gcmd.respond_info('Y max has no adjustment: it is %.3f mm' % self.y_max)
            return
        try:
            if adj:
                self._write(name, without_adjustment(cfg))
            if old_adj:
                self._write(CAL_FILE, without_section(cal))
        except (IOError, OSError) as e:
            raise gcmd.error('RESET_Y_MAX_ADJUSTMENT: could not write: %s' % e)
        self._restart(gcmd, 'Y max back to %.3f mm.' % (base if base is not None else old_base))

    def get_status(self, eventtime):
        return {'base': self.base if self.base is not None else self.y_max, 'adjustment': self.adjustment, 'y_max': self.y_max}


def load_config(config):
    return RavenYMax(config)

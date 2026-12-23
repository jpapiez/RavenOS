# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# Q651–Q655 (docs/design-q651-skew-correction.md): the Save step of the SKEW_CORRECTION button (macros/skew.cfg).
#   RAVEN_SKEW_SAVE AC= BD= AD=   checks the three measurements, SET_SKEW + SKEW_PROFILE SAVE=ravenos, sets printer.cfg's
#                                 own variable_skew_profile line to "ravenos" (un-commented, its comment kept; Q641 way),
#                                 then SAVE_CONFIG (Klipper restarts). Not during a print.
#   [raven_skew]                  (no options)
import math
import os
import re

PROFILE = 'ravenos'
SECTION = 'gcode_macro ravenos'          # compared in lower case
MIN_MM, MAX_MM = 50., 300.
MAX_DEG = 2.
AUTOSAVE = '#*# <---------------------- SAVE_CONFIG ---------------------->'
_KEY = re.compile(r'^(\s*)#?\s*(variable_skew_profile\s*[:=]\s*)(".*?"|\'.*?\'|[^#;\s]*)(.*)$')


def skew_degrees(ac, bd, ad):
    """Klipper's calc_skew_factor (extras/skew_correction.py) as an angle in degrees, or raises ValueError."""
    side = math.sqrt(2 * ac * ac + 2 * bd * bd - 4 * ad * ad) / 2.
    return math.degrees(math.atan(math.tan(math.pi / 2 - math.acos((ac * ac - side * side - ad * ad) / (2 * side * ad)))))


def check(ac, bd, ad):
    """The angle in degrees, or ValueError with a plain reason."""
    for name, v in (('AC', ac), ('BD', bd), ('AD', ad)):
        if not MIN_MM <= v <= MAX_MM:
            raise ValueError('%s = %s mm: measure again (expected %d to %d mm)' % (name, _num(v), MIN_MM, MAX_MM))
    try:
        deg = skew_degrees(ac, bd, ad)
    except (ValueError, ZeroDivisionError):
        raise ValueError('these three numbers don\'t make a square (AC %s, BD %s, AD %s): measure again'
                         % (_num(ac), _num(bd), _num(ad)))
    if abs(deg) > MAX_DEG:
        raise ValueError('that is %.2f degrees, more than %d: measure again. If the numbers are right, straighten the '
                         'frame and gantry first' % (deg, MAX_DEG))
    return deg


def _num(v):
    return ('%.3f' % v).rstrip('0').rstrip('.')


def _sections(lines):
    heads = [(i, l.strip()[1:-1].strip()) for i, l in enumerate(lines) if re.match(r'^\s*\[[^\]]+\]\s*(?:[#;].*)?$', l)]
    return [(name, i, heads[k + 1][0] if k + 1 < len(heads) else len(lines)) for k, (i, name) in enumerate(heads)]


def with_skew_profile(cfg, name=PROFILE):
    """printer.cfg with its own [gcode_macro RavenOS] variable_skew_profile = "name": a commented line is un-commented
    (its comment stays), a missing line goes under the section header, a missing section is added at the end of the
    user's own lines. The SAVE_CONFIG block below is never touched."""
    i = cfg.find(AUTOSAVE)
    own, tail = (cfg, '') if i < 0 else (cfg[:i], cfg[i:])
    lines = own.rstrip('\n').split('\n') if own.strip() else []
    value = '"%s"' % name
    sec = next(((s, e) for n, s, e in _sections(lines) if n.lower() == SECTION), None)
    if sec is None:
        lines += ['', '[gcode_macro RavenOS]', 'variable_skew_profile: %s' % value]
    else:
        s, e = sec
        hits = [n for n in range(s + 1, e) if _KEY.match(lines[n])]
        live = [n for n in hits if not lines[n].lstrip().startswith('#')]
        n = live[0] if live else (hits[0] if hits else None)
        if n is None:
            lines.insert(s + 1, 'variable_skew_profile: %s' % value)
        else:
            lines[n] = _KEY.sub(lambda m: m.group(1) + m.group(2) + value + m.group(4), lines[n])
    out = '\n'.join(lines).rstrip('\n') + '\n'
    return out + ('\n' + tail if tail else '')


class RavenSkew:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.main = self.printer.get_start_args().get('config_file') or ''
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('RAVEN_SKEW_SAVE', self.cmd_RAVEN_SKEW_SAVE,
                               desc='Skew correction Save: AC= BD= AD= (mm) → saved as profile "ravenos", switched on in '
                                    'printer.cfg, then SAVE_CONFIG')

    def cmd_RAVEN_SKEW_SAVE(self, gcmd):
        ps = self.printer.lookup_object('print_stats', None)
        if ps is not None and ps.get_status(self.printer.get_reactor().monotonic())['state'] in ('printing', 'paused'):
            raise gcmd.error('Skew correction: wait until the print has ended, then press Save again')
        if self.printer.lookup_object('skew_correction', None) is None:
            raise gcmd.error('Skew correction: this printer has no [skew_correction] section')
        ac, bd, ad = (gcmd.get_float(k) for k in ('AC', 'BD', 'AD'))
        try:
            deg = check(ac, bd, ad)
        except ValueError as e:
            # back to the window with the reason (it stays up), and an error line in the console
            msg = ('Skew correction: %s' % e).replace('"', '')
            gcmd.respond_raw('!! %s' % msg)
            if self.printer.lookup_object('gcode_macro _RAVEN_SKEW_FORM', None) is not None:
                self.printer.lookup_object('gcode').run_script_from_command('_RAVEN_SKEW_FORM ERROR="%s"' % msg)
            return
        if not self.main:
            raise gcmd.error('Skew correction: the config file is unknown')
        try:
            with open(self.main) as f:
                cfg = f.read()
        except (IOError, OSError) as e:
            raise gcmd.error('Skew correction: could not read %s: %s' % (os.path.basename(self.main), e))
        run = self.printer.lookup_object('gcode').run_script_from_command
        run('SET_SKEW XY=%s,%s,%s\nSKEW_PROFILE SAVE=%s' % (_num(ac), _num(bd), _num(ad), PROFILE))
        tmp = self.main + '.raven-tmp'
        try:
            with open(tmp, 'w') as f:
                f.write(with_skew_profile(cfg))
            os.rename(tmp, self.main)
        except (IOError, OSError) as e:
            raise gcmd.error('Skew correction: could not write %s: %s' % (os.path.basename(self.main), e))
        gcmd.respond_info('Skew correction saved: %.2f degrees (AC %s, BD %s, AD %s), profile "%s", switched on in %s. '
                          'Klipper restarts now to keep it.' % (deg, _num(ac), _num(bd), _num(ad), PROFILE,
                                                                 os.path.basename(self.main)))
        # close our measurement window first (pages/skew-form.js shows it while the flag is on)
        if self.printer.lookup_object('gcode_macro _RAVEN_SKEW_CAL', None) is not None:
            run('SET_GCODE_VARIABLE MACRO=_RAVEN_SKEW_CAL VARIABLE=form VALUE=False')
        run('SAVE_CONFIG')


def load_config(config):
    return RavenSkew(config)

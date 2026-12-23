# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS console message as ONE block (one entry in Mainsail's console), several lines inside.
# Klipper's RESPOND can only send one line per entry; a G-code line can't carry a line break.
#
#   [raven_respond]          (no options)
#   RAVEN_RESPOND [TYPE=echo|command|error] MSG="first line|second line|..."   ("|" starts a new line)
#
# TYPE as Klipper's RESPOND: echo (default, "echo:"), command ("//"), error ("!!", red in Mainsail).
#
#   RAVEN_HELLO              the RavenOS logo and version in the console (RavenOS's Moonraker part sends it when Klipper is ready)
#
# One error, one console line (Q342 follow-up): Klipper prints an error once for every macro level it passes through
# (a check in a macro called by a macro shows twice, inside START_PRINT up to four times). The same error text again
# within half a second is that same error on its way up, so it's printed only once. Klipper itself is unchanged.

import os
import subprocess

SAME_ERROR_WINDOW = 0.5  # seconds

PREFIXES = {'echo': 'echo:', 'command': '//', 'error': '!!'}


class RavenRespond:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.printer.lookup_object('gcode').register_command(
            'RAVEN_RESPOND', self.cmd_RAVEN_RESPOND,
            desc="One console message with several lines (MSG lines split by |)")
        self.printer.lookup_object('gcode').register_command(
            'RAVEN_HELLO', self.cmd_RAVEN_HELLO, desc="RavenOS logo and version in the console")
        self.version = folder_version()
        once_per_error(self.printer.lookup_object('gcode'), self.printer.get_reactor().monotonic)

    def cmd_RAVEN_RESPOND(self, gcmd):
        kind = gcmd.get('TYPE', 'echo').lower()
        if kind not in PREFIXES:
            raise gcmd.error("RAVEN_RESPOND: TYPE must be echo, command or error")
        lines = [l.strip() for l in gcmd.get('MSG', '').split('|') if l.strip()]
        if lines:
            p = PREFIXES[kind]
            gcmd.respond_raw('\n'.join('%s %s' % (p, l) for l in lines))

    def cmd_RAVEN_HELLO(self, gcmd):
        # Mainsail shows console HTML; the logo comes from the RavenOS folder through Moonraker's file API
        gcmd.respond_raw(
            '<b><p style="margin:0; color:white">Welcome to RavenOS %s</p></b>'
            '<img style="margin-top:6px" src="/server/files/config/RavenOS/assets/ravenos-logo-white.png" width="258px">'
            % self.version)


def once_per_error(gcode, clock):
    """Wrap Klipper's console error output so one error passing up through nested macros prints once."""
    orig = getattr(gcode, '_respond_error', None)
    if orig is None or getattr(orig, 'raven_once', False):
        return
    last = {'msg': None, 'at': -1e9}

    def respond_error(msg):
        now = clock()
        if msg == last['msg'] and now - last['at'] < SAME_ERROR_WINDOW:
            last['at'] = now
            return
        last['msg'], last['at'] = msg, now
        orig(msg)

    respond_error.raven_once = True
    gcode._respond_error = respond_error


def folder_version():
    """The RavenOS folder's version (git describe), '' when git can't tell. This file is linked into Klipper."""
    folder = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    try:
        out = subprocess.run(['git', '-C', folder, 'describe', '--tags', '--always'], capture_output=True,
                             text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ''
    except (OSError, subprocess.SubprocessError):
        return ''


def load_config(config):
    return RavenRespond(config)

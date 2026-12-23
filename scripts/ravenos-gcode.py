#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS G-code post-processor for IDEX printers (T8, Q106 = 2). Our own code, so slicer profiles made for
# IDEX printers print the same here:
#
#   - the first tool change (before anything prints) is commented out: START_PRINT INITIAL_TOOL picks the first tool;
#   - every later "Tn" becomes "Tn X<next x> Y<next y> [Z<next z>]" so the new tool flies straight to its next spot
#     while the old one parks. Without a wipe tower the slicer's own retract/extrude and Z moves around the change
#     are commented out, because our tool-change macro does those itself;
#   - START_PRINT gets TOTAL_TOOLSHIFTS, FIRST_X/FIRST_Y, MIN_X/MAX_X and USED_TOOLS;
#   - OrcaSlicer/SuperSlicer: the "other layers" nozzle temperatures after layer 2 become one M104 per used tool.
#
# Removed lines stay in the file as comments. Files are processed in two streaming passes into temp files next to the
# original, which is replaced only when everything worked (a crash never leaves half a file).
#
#   ravenos-gcode.py process <file>   → one JSON line: {"result": "processed"|"already", ...}
#                                                              or {"error": "..."} with exit code 1
#   ravenos-gcode.py check <file>                           → {"processed": true|false}
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from typing import Dict, List, Optional, Tuple

VERSION = "1"
HEADER = "; processed by RavenOS post-processor %s on %s"
REMOVED = "; Removed by RavenOS post-processor: "
ALREADY = re.compile(r"^; processed by (RavenOS post-processor|RatOS)(\s|\.|$)", re.I)
GENERATOR = re.compile(r"^; generated (?:by|with) (\S+) (\S+) (?:in RatOS dialect (\S+) )?on ", re.I | re.M)

# Slicer versions this behaviour was checked against; any other version still prints, with a note in the console.
TESTED = {
    "prusaslicer": ["2.8.0", "2.8.1", "2.9.0", "2.9.1", "2.9.2", "2.9.3", "2.9.4"],
    "orcaslicer": ["2.1.1", "2.2.0", "2.3.0", "2.3.1"],
    "superslicer": ["2.5.59", "2.5.60"],
}
NAMES = {"prusaslicer": "PrusaSlicer", "orcaslicer": "OrcaSlicer", "superslicer": "SuperSlicer"}

BACK = 100        # lines kept behind the current one (wipe-tower check looks 100 back)
AHEAD = 49        # lines looked at after a tool change
BEFORE = 19       # lines looked at before a tool change

NUM = r"([+-]?[\d.]+)"
RX_G01 = re.compile(r"^\s*G\s*[01](?=\D)", re.I)
RX_G23 = re.compile(r"^\s*G\s*[23](?=\D)", re.I)
RX_T = re.compile(r"^\s*T\s*(\d+)", re.I)
RX_ARG = {a: re.compile(r"%s\s*%s" % (a, NUM), re.I) for a in "XYZE"}
RX_START = re.compile(r"^START_PRINT(?=\s|$)", re.I)
RX_INITIAL = re.compile(r"\sINITIAL_TOOL=(\d+)", re.I)
RX_OTHER = re.compile(r"\sEXTRUDER_OTHER_LAYER_TEMP=(\d+(?:,\d+)*)", re.I)
RX_LAYER2 = re.compile(r"^_ON_LAYER_CHANGE LAYER=2($|[\s;])", re.I)


class GCodeError(Exception):
    pass


def parse(line: str) -> Optional[Tuple[str, Dict[str, str]]]:
    """('G1'|'G2'|'T', args) for the commands we care about, else None. G0 counts as G1."""
    if line.startswith(";"):
        return None
    code = line.split(";", 1)[0]
    if RX_G01.match(code):
        kind = "G1"
    elif RX_G23.match(code):
        kind = "G2"
    else:
        m = RX_T.match(code)
        return ("T", {"T": m.group(1)}) if m else None
    rest = code.lstrip()[2:]
    args = {}
    for a, rx in RX_ARG.items():
        m = rx.search(rest)
        if m:
            args[a] = m.group(1)
    return kind, args


def num(v: float) -> str:
    s = repr(float(v))
    return s[:-2] if s.endswith(".0") else s


def version_of(raw: str) -> str:
    m = re.match(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", raw)
    return ".".join(g or "0" for g in m.groups()) if m else raw


def is_processed(path: str) -> bool:
    """Our header or an older processor's on the first line; the old Python processor marked the end of the file instead."""
    with open(path, "rb") as f:
        if ALREADY.match(f.readline().decode("utf-8", "replace")):
            return True
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - 512))
        tail = f.read().decode("utf-8", "replace").splitlines()[-3:]
    return any(ALREADY.match(t) for t in tail)


class Line:
    __slots__ = ("text", "end", "no")

    def __init__(self, raw: str, no: int) -> None:
        body = raw.rstrip("\r\n")
        self.text, self.end, self.no = body, raw[len(body):], no

    def remove(self) -> None:
        if not self.text.startswith(REMOVED):
            self.text = REMOVED + self.text


class Processor:
    def __init__(self) -> None:
        self.warnings: List[str] = []
        self.flavour = ""
        self.slicer = ""
        self.start_no: Optional[int] = None
        self.start_text = ""
        self.initial: Optional[str] = None
        self.other_temps: Optional[List[str]] = None
        self.layer2_no: Optional[int] = None
        self.layer2_temp_nos: List[int] = []
        self.used: List[str] = []
        self.changes = 0
        self.tower: Optional[bool] = None
        self.first_x: Optional[str] = None
        self.first_y: Optional[str] = None
        self.min_x = float("inf")
        self.max_x = float("-inf")

    # ----- header -----
    def check_header(self, head: str) -> None:
        m = GENERATOR.search(head)
        if not m:
            raise GCodeError("This file doesn't say which slicer made it. Slice it with PrusaSlicer, OrcaSlicer or "
                             "SuperSlicer.")
        gen, ver, dialect = m.group(1).lower(), version_of(m.group(2)), m.group(3)
        if gen in NAMES:
            self.flavour, self.slicer = gen, "%s %s" % (NAMES[gen], ver)
            if ver not in TESTED[gen]:
                self.warnings.append("%s hasn't been tested with RavenOS yet. The print goes ahead: watch the first "
                                     "toolhead changes." % self.slicer)
        elif dialect:
            self.flavour, self.slicer = "dialect", "%s (G-code dialect %s)" % (m.group(1), dialect)
            if version_of(dialect) != "0.1.0":
                raise GCodeError("Only G-code dialect 0.1 is supported, this file uses %s." % dialect)
        else:
            raise GCodeError("Slicer '%s' isn't supported. Use PrusaSlicer, OrcaSlicer or SuperSlicer." % m.group(1))

    # ----- per line -----
    def step(self, win: List[Line], i: int) -> None:
        ln = win[i]
        t = ln.text
        if self.start_no is None:
            if t.startswith(";"):
                return
            if RX_START.match(t):
                self.start_no, self.start_text = ln.no, t
                m = RX_INITIAL.search(t)
                if m:
                    self.initial = m.group(1)
                    self.used.append(m.group(1))
                m = RX_OTHER.search(t)
                if m:
                    self.other_temps = m.group(1).split(",")
                return
            cmd = parse(t)
            if cmd and cmd[0] in ("G1", "G2", "T"):
                raise GCodeError("No START_PRINT before the first move or tool change (line %d). Put START_PRINT in "
                                 "the slicer's start G-code (see RavenOS/macros/README.md)." % ln.no)
            return
        if self.flavour in ("orcaslicer", "superslicer") and self.layer2_no is None and RX_LAYER2.match(t):
            self.layer2_no = ln.no
            for nxt in win[i + 1:i + 10]:
                if nxt.text.startswith("M104 S"):
                    self.layer2_temp_nos.append(nxt.no)
            return
        cmd = parse(t)
        if not cmd:
            return
        kind, a = cmd
        if kind == "G2":
            raise GCodeError("Arc moves (G2/G3, line %d) aren't supported: turn off arc fitting in the slicer."
                             % ln.no)
        if kind == "G1":
            if self.first_x is None and "X" in a:
                self.first_x = a["X"]
            if self.first_y is None and "Y" in a:
                self.first_y = a["Y"]
            if "X" in a:
                x = float(a["X"])
                self.min_x, self.max_x = min(self.min_x, x), max(self.max_x, x)
            return
        self.tool_change(win, i, a["T"])

    def tool_change(self, win: List[Line], i: int, tool: str) -> None:
        ln = win[i]
        self.changes += 1
        if tool not in self.used:
            self.used.append(tool)
        if self.changes == 1:
            ln.remove()
            return
        if self.tower is None:
            self.tower = any(w.text.startswith("; CP TOOLCHANGE START") for w in win[max(0, i - BACK):i])
        # before the change: back to the last X/Y move; E and Z moves go (except the two lines under ;WIPE_END)
        if not self.tower:
            stop = False
            for j in range(i - 1, max(-1, i - 1 - BEFORE), -1):
                c = parse(win[j].text)
                if not c or c[0] != "G1":
                    continue
                if "X" in c[1] or "Y" in c[1]:
                    stop = True
                    break
                wipe = any(k >= 0 and win[k].text.startswith(";WIPE_END") for k in (j - 1, j - 2))
                if ("E" in c[1] or "Z" in c[1]) and not wipe:
                    win[j].remove()
            if not stop:
                self.warnings.append("Line %d: no X/Y move found just before the tool change." % ln.no)
        # after the change: the first X/Y move is where the new tool goes; E moves and all but the last Z move go
        xy: Optional[Dict[str, str]] = None
        z: Optional[str] = None
        prev_z: Optional[Line] = None
        stop = False
        z_counts = [0, 0]
        for nxt in win[i + 1:i + 1 + AHEAD]:
            c = parse(nxt.text)
            if not c or c[0] != "G1":
                continue
            args = c[1]
            if "X" in args or "Y" in args:
                if xy is None:
                    xy = args
                else:
                    stop = True
                    break
            if not self.tower:
                if "E" in args:
                    nxt.remove()
                elif "Z" in args:
                    z = args["Z"]
                    if prev_z is not None:
                        prev_z.remove()
                    prev_z = nxt
                    z_counts[0 if xy is None else 1] += 1
        if not stop:
            self.warnings.append("Line %d: no second X/Y move found after the tool change." % ln.no)
        if max(z_counts) > 2:
            self.warnings.append("Line %d: more than two Z moves after the tool change." % ln.no)
        if xy is None or "X" not in xy or "Y" not in xy:
            raise GCodeError("Couldn't find where T%s goes after the tool change at line %d." % (tool, ln.no))
        ln.text = "T%s X%s Y%s%s" % (tool, xy["X"], xy["Y"], " Z%s" % z if z is not None else "")

    # ----- end -----
    def start_print_extra(self) -> str:
        add = ""
        if self.changes > 0:
            add += " TOTAL_TOOLSHIFTS=%d" % (self.changes - 1)
        if self.first_x is not None and self.first_y is not None:
            add += " FIRST_X=%s FIRST_Y=%s" % (self.first_x, self.first_y)
        if self.min_x <= self.max_x:
            add += " MIN_X=%s MAX_X=%s" % (num(self.min_x), num(self.max_x))
        if self.used:
            add += " USED_TOOLS=%s" % ",".join(self.used)
        return add

    def layer2_extra(self) -> str:
        if not (self.used and self.other_temps and self.layer2_no is not None):
            return ""
        out = ""
        for tool in self.used:
            n = int(tool)
            if n < len(self.other_temps):
                out += "\nM104 S%s T%s" % (self.other_temps[n], tool)
        return out


def temp_folder(path: str, tmp_dir: Optional[str]) -> str:
    """Where the temp files go. Moonraker reports every file written in a folder it watches, and the final
    rename of a temp file from there shows up in Mainsail as a second, empty entry. So the temp files go in
    tmp_dir (outside Moonraker's folders) when it is on the same drive as the file, else next to the file."""
    folder = os.path.dirname(os.path.abspath(path))
    if not tmp_dir:
        return folder
    try:
        os.makedirs(tmp_dir, exist_ok=True)
        if os.stat(tmp_dir).st_dev == os.stat(folder).st_dev:
            return tmp_dir
    except OSError:
        pass
    return folder


def process(path: str, tmp_dir: Optional[str] = None) -> Dict[str, object]:
    if is_processed(path):
        return {"result": "already"}
    p = Processor()
    folder = temp_folder(path, tmp_dir)
    tmp1 = tmp2 = None
    try:
        fd, tmp1 = tempfile.mkstemp(prefix=".ravenos-", suffix=".tmp", dir=folder)
        os.close(fd)
        # pass 1: line by line with a window BACK lines behind and AHEAD lines in front
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as src, \
                open(tmp1, "w", encoding="utf-8", errors="surrogateescape", newline="") as out:
            reader = (Line(raw, n) for n, raw in enumerate(src, 1))
            win: List[Line] = []
            for ln in reader:
                win.append(ln)
                if len(win) == 3:
                    break
            p.check_header("\n".join(w.text for w in win))
            cur = 0
            eof = False
            while cur < len(win):
                # top up the look-ahead
                while not eof and len(win) - cur <= AHEAD:
                    ln = next(reader, None)
                    if ln is None:
                        eof = True
                    else:
                        win.append(ln)
                p.step(win, cur)
                cur += 1
                # write out what lies far enough behind, in chunks
                if cur > BACK + 2000:
                    cut = cur - BACK
                    out.writelines(w.text + w.end for w in win[:cut])
                    del win[:cut]
                    cur -= cut
            out.writelines(w.text + w.end for w in win)
        if p.start_no is None:
            raise GCodeError("No START_PRINT in this file. Put START_PRINT in the slicer's start G-code "
                             "(see RavenOS/macros/README.md).")
        # pass 2: header line, START_PRINT values, layer 2 temperatures
        fd, tmp2 = tempfile.mkstemp(prefix=".ravenos-", suffix=".tmp", dir=folder)
        os.close(fd)
        layer2 = p.layer2_extra()
        stamp = time.strftime("%Y-%m-%d at %H:%M:%S UTC", time.gmtime())
        with open(tmp1, encoding="utf-8", errors="surrogateescape", newline="") as src, \
                open(tmp2, "w", encoding="utf-8", errors="surrogateescape", newline="") as out:
            first = True
            for n, raw in enumerate(src, 1):
                ln = Line(raw, n)
                nl = ln.end or "\n"
                if first:
                    out.write(HEADER % (VERSION, stamp) + nl)
                    first = False
                if n == p.start_no:
                    ln.text = ln.text.rstrip() + p.start_print_extra()
                elif n == p.layer2_no and layer2:
                    ln.text = ln.text.rstrip() + layer2.replace("\n", nl)
                elif layer2 and n in p.layer2_temp_nos:
                    ln.remove()
                out.write(ln.text + ln.end)
        os.chmod(tmp2, os.stat(path).st_mode & 0o777)
        os.replace(tmp2, path)
        tmp2 = None
    finally:
        for t in (tmp1, tmp2):
            if t and os.path.exists(t):
                os.unlink(t)
    return {"result": "processed", "slicer": p.slicer, "tool_changes": max(p.changes - 1, 0),
            "used_tools": p.used, "warnings": p.warnings}


def main(argv: List[str]) -> int:
    tmp_dir = None
    if len(argv) == 4 and argv[0] == "process" and argv[2] == "--tmp":
        tmp_dir = argv[3]
    elif len(argv) != 2 or argv[0] not in ("process", "check"):
        print("usage: ravenos-gcode.py process <file> [--tmp <folder>] | check <file>", file=sys.stderr)
        return 2
    try:
        if argv[0] == "check":
            print(json.dumps({"processed": is_processed(argv[1])}))
        else:
            print(json.dumps(process(argv[1], tmp_dir)))
        return 0
    except GCodeError as e:
        print(json.dumps({"error": str(e)}))
        return 1
    except OSError as e:
        print(json.dumps({"error": "Can't read or write the file: %s" % e}))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

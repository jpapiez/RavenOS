# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS's Moonraker part (Q101/Q103, T8). Linked into Moonraker's components by the installer, enabled by [ravenos] in
# moonraker.conf.
#
# IDEX printers (T8, Q106 = 2): every uploaded .gcode goes through our post-processor (scripts/ravenos-gcode.py) in
# the background, and the IDEX SDCARD_PRINT_FILE macro calls the remote method "ravenos_print" so a file that isn't
# processed yet (still uploading, failed before) is processed first; the print starts when that's done, or the reason
# it can't is shown in the console. Single-tool printers are left alone.
#
# It does three things for "Your boards need flashing":
#   - puts the notification under Mainsail's bell (a Moonraker warning) while the boards need flashing;
#   - gives the RavenOS "Flash boards" page and the app their calls:
#       GET /server/ravenos/flash, POST /server/ravenos/flash/start | cancel | close
#   - notices on its own when Klipper refuses a board (protocol error) and remembers the boards' firmware versions
#     each time Klipper is ready, so the check after an update has something to compare.
# The work itself is done by RavenOS/scripts/ravenos-flash-update.py; Start runs it as root (sudoers entry from the
# installer) in its own transient service, so it carries on if Moonraker restarts.
#
# A/B safety (design-ab-upgrades.md §9) for the RavenOS "System safety" page: GET /server/ravenos/ab,
# POST /server/ravenos/ab/copy | back | again. The root-owned /usr/local/sbin/ravenos-ab does the work (sudoers line
# from ravenos-system.sh); on a drive with one system it answers {"ab": false}.
#
# Nozzle brush button (user 2026-12-14): each time Klipper is ready, NOZZLE_WIPE is put in Mainsail's Filament macro group
# when nozzle_wipe_enable is True, and taken out again when it's False. Shown only while the printer stands (it leaves the
# nozzle at scrub_temp). A NOZZLE_WIPE button the user placed or deleted themselves is left as it is.
#
# Chamber heater buttons (Q414/Q416, user 2026-12-14): the same way, CHAMBER_HEATER_ON / CHAMBER_HEATER_OFF /
# PID_CALIBRATE_CHAMBER_HEATER go into Mainsail's Chamber group while chamber_heater_enable is True. The theme hid that
# group in every printer state (filter buttons included); installs made before the fix get it shown once. Only the
# missing ones are added: a button already placed (by the user, or left from an older setup) stays where it is.
#
# Mainsail button tidy (2026-12-17, docs/audit-ratos-removal.md A1 in RavenOS-Configurator): once per printer, as soon
# as Mainsail has settings, buttons left from an older setup are tidied: the old calibrate name becomes
# BEACON_RAVENOS_CALIBRATE, buttons for macros this printer doesn't have and doubles in a group go, CALIBRATE_BED_MESH
# joins the Calibration group, the old slicer-only section macro is hidden from the macro list, and a Chamber group
# hidden in every state is shown. Changes the user makes afterwards are never touched.
#
# Screen rotation (Q297 = 3) for the RavenOS System page: GET /server/ravenos/screen → {"screen", "rotation"},
# POST /server/ravenos/screen?rotation=0|90|180|270. The root-owned /usr/local/sbin/ravenos-screen does the work.
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from ..common import KlippyState, RequestType

if TYPE_CHECKING:
    from ..common import WebRequest
    from ..confighelper import ConfigHelper

WARN_ID = "ravenos_flash"
AB = "/usr/local/sbin/ravenos-ab"
SCREEN = "/usr/local/sbin/ravenos-screen"
# New system parts after a RavenOS update (design-ab-upgrades.md §10b, Q382 = 2): GET /server/ravenos/parts,
# POST /server/ravenos/parts/install. The root-owned /usr/local/sbin/ravenos-parts does the work (sudoers line from
# ravenos-system.sh); a Pi set up before it answers {"parts": false}.
PARTS = "/usr/local/sbin/ravenos-parts"
PAGE = "/r3dtech/flash/"
PROTOCOL_ERROR = re.compile(r"protocol error|command format mismatch|update the micro-?controller", re.I)
TEXT = {
    "needed": "RavenOS: your boards need flashing. This Klipper update requires your boards to be flashed. "
              "Open RavenOS → Flash boards (%s) and press Start." % PAGE,
    "cancelled": "RavenOS: your boards still need flashing. Klipper can't talk to them until they're flashed. "
                 "Open RavenOS → Flash boards (%s)." % PAGE,
    "waiting": "RavenOS: your boards will be flashed when the print has finished (%s)." % PAGE,
    "flashing": "RavenOS: flashing your boards… Don't switch the printer off (%s)." % PAGE,
    "manual": "RavenOS: a board needs you before Klipper can start. Open RavenOS → Flash boards (%s)." % PAGE,
}


class RavenOS:
    def __init__(self, config: ConfigHelper) -> None:
        self.server = config.get_server()
        self.eventloop = self.server.get_event_loop()
        cfg_dir = self.server.lookup_component("file_manager").get_directory("config")
        self.dir = os.path.expanduser(config.get("path", os.path.join(cfg_dir, "RavenOS")))
        self.script = os.path.join(self.dir, "scripts", "ravenos-flash-update.py")
        self.gcode_script = os.path.join(self.dir, "scripts", "ravenos-gcode.py")
        self.gcodes = self.server.lookup_component("file_manager").get_directory("gcodes")
        self.idex = False
        self.jobs: Dict[str, asyncio.Future] = {}
        self.state_file = os.path.join(self.dir, "firmware", "flash-state.json")
        self.warned = ""
        self.marking = False
        self.stale = 0
        for ep, rt, cb in (("/server/ravenos/flash", RequestType.GET, self._get),
                           ("/server/ravenos/flash/start", RequestType.POST, self._start),
                           ("/server/ravenos/flash/cancel", RequestType.POST, self._cancel),
                           ("/server/ravenos/flash/close", RequestType.POST, self._close),
                           ("/server/ravenos/ab", RequestType.GET, self._ab_get),
                           ("/server/ravenos/ab/copy", RequestType.POST, self._ab_copy),
                           ("/server/ravenos/ab/back", RequestType.POST, self._ab_back),
                           ("/server/ravenos/ab/again", RequestType.POST, self._ab_again),
                           ("/server/ravenos/screen", RequestType.GET | RequestType.POST, self._screen_ep),
                           ("/server/ravenos/parts", RequestType.GET, self._parts_get),
                           ("/server/ravenos/parts/install", RequestType.POST, self._parts_install)):
            self.server.register_endpoint(ep, rt, cb)
        self.server.register_event_handler("server:klippy_ready", self._on_ready)
        self.server.register_event_handler("file_manager:filelist_changed", self._on_files)
        self.server.register_remote_method("ravenos_print", self._remote_print)
        self.timer = self.eventloop.register_timer(self._tick)

    async def component_init(self) -> None:
        self.timer.start(delay=2.)

    def close(self) -> None:
        self.timer.stop()

    # ----- state -----
    def _state(self) -> Dict[str, Any]:
        try:
            with open(self.state_file) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {"state": "none"}

    async def _run(self, *args: str, root: bool = False) -> List[Any]:
        cmd = ["python3", "-I", self.script, *args]
        if root:
            cmd = ["sudo", "-n", "/usr/bin/python3", "-I", self.script, *args]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        return [proc.returncode, out.decode(errors="replace").strip()]

    async def _tick(self, eventtime: float) -> float:
        try:
            await self._check()
        except Exception:
            logging.exception("ravenos: tick failed")
        return eventtime + 5.

    async def _check(self) -> None:
        st = self._state()
        state = st.get("state", "none")
        # Klipper refused a board without the update check having marked it (e.g. updated outside Moonraker)
        kc = self.server.lookup_component("klippy_connection")
        if (state not in TEXT and not self.marking and kc.state == KlippyState.ERROR
                and PROTOCOL_ERROR.search(kc.state_message or "")):
            self.marking = True
            try:
                await self._run("mark-protocol-error")
            finally:
                self.marking = False
            st = self._state()
            state = st.get("state", "none")
        # the flashing service died without finishing (power cut, crash): don't show "flashing" for ever
        if state in ("flashing", "waiting"):
            proc = await asyncio.create_subprocess_exec(
                "systemctl", "is-active", "--quiet", "ravenos-flash-update")
            self.stale = 0 if await proc.wait() == 0 else self.stale + 1
            if self.stale >= 3:
                st["state"] = "manual"
                st.setdefault("log", []).append("The flashing stopped before it finished. Press Try again.")
                self._write(st)
                state, self.stale = "manual", 0
        text = TEXT.get(state, "")
        if text != self.warned:
            if text:
                self.server.add_warning(text, WARN_ID, log=False)
            else:
                self.server.remove_warning(WARN_ID)
            self.warned = text

    def _write(self, st: Dict[str, Any]) -> None:
        tmp = self.state_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f, indent=1)
        os.replace(tmp, self.state_file)

    async def _on_ready(self) -> None:
        # the welcome each time Moonraker connects to a ready Klipper (Klipper start AND Moonraker start): Moonraker
        # keeps the console only in memory, so a Moonraker restart would otherwise leave it without the welcome. Its
        # own task, so a busy G-code queue never holds up the rest (user 2026-12-14)
        self.eventloop.create_task(self._hello())
        await self._read_printer()
        if self._state().get("state") not in ("flashing", "waiting"):
            await self._run("save-versions")

    async def _hello(self) -> None:
        try:
            await self.server.lookup_component("klippy_apis").run_gcode("RAVEN_HELLO", None)
        except Exception:
            logging.exception("ravenos: couldn't send the welcome")

    # ----- IDEX post-processor -----
    async def _read_printer(self) -> None:
        try:
            kapis = self.server.lookup_component("klippy_apis")
            res = await kapis.query_objects({"configfile": ["settings"]})
            settings = res.get("configfile", {}).get("settings", {})
        except Exception:
            logging.exception("ravenos: couldn't read Klipper's settings")
            return
        self.idex = "dual_carriage" in settings
        macro = settings.get("gcode_macro ravenos", {})
        try:
            await self._sync_tidy({k[len("gcode_macro "):].upper() for k in settings if k.startswith("gcode_macro ")})
        except Exception:
            logging.exception("ravenos: couldn't tidy Mainsail's macro buttons")
        try:
            await self._sync_wipe_button(str(macro.get("variable_nozzle_wipe_enable", "False")).strip().lower() == "true")
        except Exception:
            logging.exception("ravenos: couldn't update the NOZZLE_WIPE button")
        try:
            await self._sync_chamber_buttons(str(macro.get("variable_chamber_heater_enable", "False")).strip().lower() == "true")
        except Exception:
            logging.exception("ravenos: couldn't update the chamber heater buttons")
        try:
            await self._sync_empty_groups()
        except Exception:
            logging.exception("ravenos: couldn't update empty Mainsail groups")

    # ----- empty Mainsail groups hidden, shown again once they have buttons (Q526 rule 3) -----
    async def _sync_empty_groups(self) -> None:
        db = self.server.lookup_component("database")
        macros = await db.get_item("mainsail", "macros", None)
        hid = await db.get_item("ravenos", "empty_groups_hidden", {})
        new, now = self._empty_groups(macros, hid if isinstance(hid, dict) else {})
        logging.info("ravenos: empty Mainsail groups hidden by RavenOS: %s -> %s, %s", sorted(hid), sorted(now),
                     "no Mainsail settings yet" if not isinstance(macros, dict) else
                     ("Mainsail macros updated" if new is not None else "nothing to change"))
        if new is not None:
            await db.insert_item("mainsail", "macros", new)
        if now != hid:
            await db.insert_item("ravenos", "empty_groups_hidden", now)

    @staticmethod
    def _empty_groups(macros: Any, hid: Dict[str, Any]) -> "tuple[Any, Dict[str, Any]]":
        """(new Mainsail macros value or None = unchanged, {group id: its show flags before RavenOS hid it}).
        A named group with no buttons is hidden; when it has buttons again it gets its old flags back. A group hidden by
        the user (not in hid) is never shown here."""
        groups = macros.get("macrogroups") if isinstance(macros, dict) else None
        if not isinstance(groups, dict):
            return None, hid
        flags = ("showInStandby", "showInPause", "showInPrinting")
        out, now, changed = dict(groups), {}, False
        for gid, g in groups.items():
            if not isinstance(g, dict) or not str(g.get("name", "")).strip() or not isinstance(g.get("macros", []), list):
                continue
            shows = any(g.get(f) for f in flags)
            if not g.get("macros"):
                if gid in hid:
                    now[gid] = hid[gid]
                elif shows:
                    now[gid] = {f: bool(g.get(f)) for f in flags}
                    out[gid] = dict(g, **{f: False for f in flags})
                    changed = True
            elif gid in hid and not shows:
                old = hid[gid] if isinstance(hid[gid], dict) else {}
                out[gid] = dict(g, **{f: bool(old.get(f, True)) for f in flags})
                changed = True
        return (dict(macros, macrogroups=out) if changed else None), now

    # ----- Mainsail buttons left from an older setup (audit-ratos-removal A1, Q519–Q521) -----
    async def _sync_tidy(self, have: "set[str]") -> None:
        db = self.server.lookup_component("database")
        macros = await db.get_item("mainsail", "macros", None)
        done = int(await db.get_item("ravenos", "mainsail_tidy", 0))
        new, now = self._tidy_buttons(macros, have, done)
        logging.info("ravenos: Mainsail button tidy: version %s -> %s, %s", done, now,
                     "no Mainsail settings yet" if not isinstance(macros, dict) else
                     ("Mainsail macros updated" if new is not None else "nothing to change"))
        if new is not None:
            await db.insert_item("mainsail", "macros", new)
        if now != done:
            await db.insert_item("ravenos", "mainsail_tidy", now)

    @staticmethod
    def _tidy_buttons(macros: Any, have: "set[str]", done: int) -> "tuple[Any, int]":
        """Once per printer: (new Mainsail macros value or None = unchanged, tidy version now).
        Old calibrate name → BEACON_RAVENOS_CALIBRATE; buttons for macros this printer doesn't have and doubles in a group
        go; CALIBRATE_BED_MESH joins the Calibration group; the old slicer-only section macro is hidden from the macro list;
        a Chamber group hidden in every printer state (old theme) is shown. Version 2 (Q526): groups with no name and no
        buttons go. Version 3 (Q651): SKEW_CORRECTION joins the Calibration group; it only counts as done once Klipper
        has that macro (Moonraker can start before Klipper has loaded the new macros). Version 4 (Q656): SKEW_SAVE joins
        the Calibration group after SKEW_CORRECTION, done only once Klipper has it. Version 5 (Q658): the SKEW_SAVE
        button goes again (our own measurement window replaced it), done once Klipper no longer has that macro. Later
        changes by the user are never touched."""
        up = {str(h).upper() for h in have}
        if "SKEW_CORRECTION" not in up:
            version = 2
        elif "SKEW_SAVE" in up:
            version = 4
        else:
            version = 5
        if done >= version or not isinstance(macros, dict) or not isinstance(macros.get("macrogroups"), dict):
            return None, done
        if done >= 1:
            groups = dict(macros["macrogroups"])
        else:
            groups = RavenOS._tidy_v1(macros, have)
        if done < 2:
            groups = {k: g for k, g in groups.items() if not (isinstance(g, dict) and not str(g.get("name", "")).strip()
                                                              and not g.get("macros"))}
        if done < 3:
            groups = RavenOS._join_calibration(groups, have, "SKEW_CORRECTION", None)
        if done < 4 and version == 4:
            groups = RavenOS._join_calibration(groups, have, "SKEW_SAVE", "SKEW_CORRECTION")
        if done < 5 and version == 5:
            groups = RavenOS._drop_button(groups, "SKEW_SAVE")
        new = dict(macros, macrogroups=groups)
        hidden = [str(h) for h in macros.get("hiddenMacros") or []]
        if done < 1 and "RATOS" in {str(h).upper() for h in have} and "RATOS" not in hidden:
            new["hiddenMacros"] = hidden + ["RATOS"]
        return (new if new != macros else None), version

    @staticmethod
    def _tidy_v1(macros: Dict[str, Any], have: "set[str]") -> Dict[str, Any]:
        have = {str(h).upper() for h in have}
        flags = ("showInStandby", "showInPause", "showInPrinting")
        groups: Dict[str, Any] = {}
        for gid, g in macros["macrogroups"].items():
            if not isinstance(g, dict) or not isinstance(g.get("macros", []), list):
                groups[gid] = g
                continue
            g = dict(g)
            seen: "set[str]" = set()
            kept = []
            for m in g.get("macros") or []:
                if not isinstance(m, dict):
                    kept.append(m)
                    continue
                name = str(m.get("name", "")).upper()
                if name == "BEACON_RATOS_CALIBRATE":
                    m, name = dict(m, name="BEACON_RAVENOS_CALIBRATE"), "BEACON_RAVENOS_CALIBRATE"
                if name in seen or name not in have:
                    continue
                seen.add(name)
                kept.append(m)
            g["macros"] = kept
            if str(g.get("name", "")).strip().lower() == "chamber" and not any(g.get(f) for f in flags):
                g.update({f: True for f in flags})
            groups[gid] = g
        placed = {str(m.get("name", "")).upper() for g in groups.values() if isinstance(g, dict)
                  for m in g.get("macros") or [] if isinstance(m, dict)}
        if "CALIBRATE_BED_MESH" not in placed:
            groups = RavenOS._join_calibration(groups, have, "CALIBRATE_BED_MESH", "BEACON_RAVENOS_CALIBRATE")
        for g in groups.values():
            if isinstance(g, dict) and isinstance(g.get("macros"), list):
                g["macros"] = [dict(m, pos=i + 1) if isinstance(m, dict) else m for i, m in enumerate(g["macros"])]
        return groups

    @staticmethod
    def _drop_button(groups: Dict[str, Any], name: str) -> Dict[str, Any]:
        """NAME's button out of every group (positions renumbered); groups without it unchanged."""
        out = dict(groups)
        for k, g in groups.items():
            if not isinstance(g, dict) or not isinstance(g.get("macros"), list):
                continue
            ms = [m for m in g["macros"] if not (isinstance(m, dict) and str(m.get("name", "")).upper() == name)]
            if len(ms) != len(g["macros"]):
                out[k] = dict(g, macros=[dict(m, pos=i + 1) if isinstance(m, dict) else m for i, m in enumerate(ms)])
        return out

    @staticmethod
    def _join_calibration(groups: Dict[str, Any], have: "set[str]", name: str, after: Optional[str]) -> Dict[str, Any]:
        """NAME's button into the Calibration group (after AFTER's button, else last), when this printer has the macro
        and no group has the button yet; no Calibration group = unchanged."""
        have = {str(h).upper() for h in have}
        placed = {str(m.get("name", "")).upper() for g in groups.values() if isinstance(g, dict)
                  for m in g.get("macros") or [] if isinstance(m, dict)}
        cal = next((k for k, g in groups.items() if isinstance(g, dict) and isinstance(g.get("macros"), list)
                    and str(g.get("name", "")).strip().lower() == "calibration"), None)
        if cal is None or name not in have or name in placed:
            return groups
        ms = list(groups[cal]["macros"])
        at = next((i + 1 for i, m in enumerate(ms) if after and isinstance(m, dict)
                   and str(m.get("name", "")).upper() == after), len(ms))
        ms.insert(at, {"name": name, "color": "group",
                       "showInStandby": True, "showInPrinting": False, "showInPause": False})
        ms = [dict(m, pos=i + 1) if isinstance(m, dict) else m for i, m in enumerate(ms)]
        return dict(groups, **{cal: dict(groups[cal], macros=ms)})

    # ----- nozzle brush button in Mainsail -----
    async def _sync_wipe_button(self, on: bool) -> None:
        db = self.server.lookup_component("database")
        # no Mainsail settings yet: Mainsail fills them from our theme on its first start (Q367), so don't make the
        # namespace before that; the next Klipper start adds the button
        macros = await db.get_item("mainsail", "macros", None)
        added = bool(await db.get_item("ravenos", "wipe_button_added", False))
        new, now = self._wipe_buttons(macros, on, added)
        logging.info("ravenos: NOZZLE_WIPE button: switch %s, ours %s -> %s, %s", "on" if on else "off", added, now,
                     "no Mainsail settings yet" if not isinstance(macros, dict) else
                     ("Mainsail macros updated" if new is not None else "nothing to change"))
        if new is not None:
            await db.insert_item("mainsail", "macros", new)
        if now != added:
            await db.insert_item("ravenos", "wipe_button_added", now)

    @staticmethod
    def _wipe_buttons(macros: Any, on: bool, added: bool) -> "tuple[Any, bool]":
        """(new Mainsail macros value or None = unchanged, whether the button is ours now)."""
        groups = macros.get("macrogroups") if isinstance(macros, dict) else None
        if not isinstance(groups, dict):
            return None, added
        name = "NOZZLE_WIPE"

        def has(g: Any) -> bool:
            return isinstance(g, dict) and any(isinstance(m, dict) and str(m.get("name", "")).upper() == name
                                               for m in g.get("macros") or [])
        fid = next((k for k, g in groups.items() if isinstance(g, dict)
                    and str(g.get("name", "")).strip().lower() == "filament" and isinstance(g.get("macros", []), list)), None)
        flags = ("showInStandby", "showInPause", "showInPrinting")
        if on:
            # already there (ours or the user's), or ours and the user deleted it: leave it
            if added or any(has(g) for g in groups.values()):
                return None, added
            # Q526: switched on with no Filament group: make one; a hidden one is shown, so the button can be seen
            if fid is None:
                fid = "ravenos-filament"
                g = {"name": "Filament", "color": "primary", "colorCustom": "#fff", "macros": []}
            else:
                g = dict(groups[fid])
            if not any(g.get(f) for f in flags):
                g.update({f: True for f in flags})
            ms = list(g.get("macros") or [])
            ms.append({"pos": len(ms) + 1, "name": name, "color": "group",
                       "showInStandby": True, "showInPrinting": False, "showInPause": False})
            g["macros"] = ms
            return dict(macros, macrogroups=dict(groups, **{fid: g})), True
        if not added:
            return None, False
        if fid is None or not has(groups[fid]):
            return None, False
        g = dict(groups[fid])
        kept = [m for m in g.get("macros") or [] if not (isinstance(m, dict) and str(m.get("name", "")).upper() == name)]
        g["macros"] = [dict(m, pos=i + 1) if isinstance(m, dict) else m for i, m in enumerate(kept)]
        return dict(macros, macrogroups=dict(groups, **{fid: g})), False

    # ----- chamber heater buttons in Mainsail -----
    async def _sync_chamber_buttons(self, on: bool) -> None:
        db = self.server.lookup_component("database")
        macros = await db.get_item("mainsail", "macros", None)
        added = bool(await db.get_item("ravenos", "chamber_buttons_added", False))
        shown = bool(await db.get_item("ravenos", "chamber_group_shown", False))
        new, now, shown_now = self._chamber_buttons(macros, on, added, shown)
        logging.info("ravenos: chamber heater buttons: switch %s, ours %s -> %s, group shown %s -> %s, %s",
                     "on" if on else "off", added, now, shown, shown_now,
                     "no Mainsail settings yet" if not isinstance(macros, dict) else
                     ("Mainsail macros updated" if new is not None else "nothing to change"))
        if new is not None:
            await db.insert_item("mainsail", "macros", new)
        if now != added:
            await db.insert_item("ravenos", "chamber_buttons_added", now)
        if shown_now != shown:
            await db.insert_item("ravenos", "chamber_group_shown", shown_now)

    @staticmethod
    def _chamber_buttons(macros: Any, on: bool, added: bool, shown: bool) -> "tuple[Any, bool, bool]":
        """(new Mainsail macros value or None = unchanged, whether the buttons are ours now, group-shown fix done)."""
        groups = macros.get("macrogroups") if isinstance(macros, dict) else None
        if not isinstance(groups, dict):
            return None, added, shown
        # (name, standby, printing, pause): ON and the PID tune only while the printer stands
        buttons = [("CHAMBER_HEATER_ON", True, False, False), ("CHAMBER_HEATER_OFF", True, True, True),
                   ("PID_CALIBRATE_CHAMBER_HEATER", True, False, False)]
        names = {b[0] for b in buttons}
        flags = ("showInStandby", "showInPause", "showInPrinting")
        cid = next((k for k, g in groups.items() if isinstance(g, dict)
                    and str(g.get("name", "")).strip().lower() == "chamber" and isinstance(g.get("macros", []), list)), None)
        changed = False
        if cid is None:
            if not on or added:
                return None, added, True
            # Q526: switched on with no Chamber group: make one, so the buttons can be seen
            cid, shown, changed = "ravenos-chamber", True, True
            groups = dict(groups, **{cid: {"name": "Chamber", "color": "primary", "colorCustom": "#fff",
                                           **{f: True for f in flags}, "macros": []}})
        g = dict(groups[cid])
        # Q416, once: the old theme's group hidden in every state comes on; a group the user hid later stays hidden
        if not shown:
            if not any(g.get(f) for f in flags):
                g.update({f: True for f in flags})
                changed = True
            shown = True

        def ours(m: Any) -> bool:
            return isinstance(m, dict) and str(m.get("name", "")).upper() in names
        if on and not added:
            # only the ones not placed anywhere yet: a button already there (the user's own, or one left from an older
            # setup) stays where it is, the missing ones are added (the 300 had ON twice and no OFF, 2026-12-17)
            placed = {str(m.get("name", "")).upper() for gr in groups.values() if isinstance(gr, dict)
                      for m in gr.get("macros") or [] if isinstance(m, dict)}
            ms = list(g.get("macros") or [])
            for name, st, pr, pa in buttons:
                if name not in placed:
                    ms.append({"pos": len(ms) + 1, "name": name, "color": "group",
                               "showInStandby": st, "showInPrinting": pr, "showInPause": pa})
                    changed = True
            g["macros"] = ms
            # Q526: switched on = the group can be seen, even one hidden by the user before
            if not any(g.get(f) for f in flags):
                g.update({f: True for f in flags})
                changed = True
            added = True
        elif not on and added:
            kept = [m for m in g.get("macros") or [] if not ours(m)]
            if len(kept) != len(g.get("macros") or []):
                g["macros"] = [dict(m, pos=i + 1) if isinstance(m, dict) else m for i, m in enumerate(kept)]
                changed = True
            added = False
        if not changed:
            return None, added, shown
        return dict(macros, macrogroups=dict(groups, **{cid: g})), added, shown

    async def _on_files(self, info: Dict[str, Any]) -> None:
        item = info.get("item", {})
        if (self.idex and info.get("action") in ("create_file", "move_file") and item.get("root") == "gcodes"
                and str(item.get("path", "")).lower().endswith(".gcode")):
            self._process(item["path"])

    def _process(self, rel: str) -> asyncio.Future:
        """One run per file at a time; a second request for the same file waits for the first."""
        job = self.jobs.get(rel)
        if job is None or job.done():
            job = self.eventloop.create_task(self._process_now(rel))
            self.jobs[rel] = job
        return job

    async def _process_now(self, rel: str) -> Dict[str, Any]:
        path = os.path.join(self.gcodes, rel)
        # temp files outside Moonraker's folders (printer_data/.ravenos-tmp), else Mainsail shows ghost entries
        tmp = os.path.join(os.path.dirname(os.path.realpath(self.gcodes)), ".ravenos-tmp")
        args = ["python3", "-I", self.gcode_script, "process", path, "--tmp", tmp]
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate()
        try:
            res = json.loads(out.decode(errors="replace").strip().splitlines()[-1])
        except (ValueError, IndexError):
            res = {"error": (err.decode(errors="replace").strip() or "the post-processor crashed")[-300:]}
        if res.get("result") == "processed":
            logging.info("ravenos: processed %s (%s, %s tool changes)", rel, res.get("slicer"), res.get("tool_changes"))
        elif "error" in res:
            logging.info("ravenos: can't process %s: %s", rel, res["error"])
        return res

    async def _remote_print(self, filename: str = "") -> None:
        """Klipper's IDEX SDCARD_PRINT_FILE: process the file if needed, then start it (or say why not)."""
        kapis = self.server.lookup_component("klippy_apis")
        rel = filename.lstrip("/")
        quoted = rel.replace('"', '\\"')
        try:
            res = await self._process(rel)
        except Exception as e:
            res = {"error": str(e)}
        if "error" in res:
            msg = ("RavenOS can't print %s: %s" % (rel, res["error"])).replace('"', "'")
            await kapis.run_gcode('RESPOND TYPE=error MSG="%s"' % msg, None)
            return
        for w in res.get("warnings", []):
            await kapis.run_gcode('RESPOND TYPE=echo MSG="RavenOS: %s"' % str(w).replace('"', "'"), None)
        await kapis.run_gcode('_RAVEN_BASE_SDCARD_PRINT_FILE FILENAME="%s"' % quoted, None)

    # ----- endpoints -----
    async def _get(self, web_request: WebRequest) -> Dict[str, Any]:
        return self._state()

    async def _start(self, web_request: WebRequest) -> Dict[str, Any]:
        if self._state().get("state") not in ("needed", "cancelled", "manual"):
            raise self.server.error("Nothing to flash right now", 409)
        rc, out = await self._run("start", root=True)
        if rc != 0:
            raise self.server.error("Couldn't start flashing: %s" % (out or "exit %d" % rc), 500)
        await asyncio.sleep(1.)
        await self._check()
        return self._state()

    async def _cancel(self, web_request: WebRequest) -> Dict[str, Any]:
        rc, out = await self._run("cancel")
        if rc != 0:
            raise self.server.error("Can't cancel now", 409)
        await self._check()
        return self._state()

    async def _close(self, web_request: WebRequest) -> Dict[str, Any]:
        await self._run("close")
        await self._check()
        return self._state()

    # ----- A/B safety -----
    async def _ab(self, *args: str) -> List[Any]:
        if not os.path.exists(AB):
            return [127, ""]
        proc = await asyncio.create_subprocess_exec(
            "sudo", "-n", AB, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate()
        return [proc.returncode, out.decode(errors="replace").strip(), err.decode(errors="replace").strip()]

    async def _ab_get(self, web_request: WebRequest) -> Dict[str, Any]:
        res = await self._ab("status")
        if res[0] == 127:  # no A/B helper installed: a drive with one system
            return {"ab": False}
        # "one system" only when the helper says so; a failure (e.g. right after a restart, the data partition not
        # mounted yet) is an error, so the page keeps waiting instead of showing "One system on this drive"
        if res[0] != 0:
            msg = ((res[2] if len(res) > 2 else "") or res[1] or "exit %d" % res[0]).strip().splitlines()[-1]
            raise self.server.error(msg.replace("ravenos-ab: ", "").strip(), 503)
        try:
            return json.loads(res[1].splitlines()[-1])
        except (ValueError, IndexError):
            raise self.server.error("the A/B state couldn't be read", 503)

    async def _ab_do(self, *args: str) -> Dict[str, Any]:
        rc, out, *err = await self._ab(*args)
        if rc != 0:
            # our own reason is the last line ("ravenos-ab: …"); systemd's lines before it aren't for the user
            msg = ((err[0] if err else "") or out or "exit %d" % rc).strip().splitlines()[-1]
            raise self.server.error(msg.replace("ravenos-ab: ", "").strip(), 409)
        return {"started": True}

    async def _ab_copy(self, web_request: WebRequest) -> Dict[str, Any]:
        return await self._ab_do("copy", "now")

    async def _ab_back(self, web_request: WebRequest) -> Dict[str, Any]:
        return await self._ab_do("back")

    async def _ab_again(self, web_request: WebRequest) -> Dict[str, Any]:
        return await self._ab_do("again")

    # ----- screen rotation (Q297 = 3) -----
    async def _screen(self, *args: str) -> List[Any]:
        if not os.path.exists(SCREEN):
            return [127, "", ""]
        proc = await asyncio.create_subprocess_exec(
            "sudo", "-n", SCREEN, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate()
        return [proc.returncode, out.decode(errors="replace").strip(), err.decode(errors="replace").strip()]

    async def _screen_ep(self, web_request: WebRequest) -> Dict[str, Any]:
        if web_request.get_request_type() == RequestType.POST:
            return await self._screen_set(web_request)
        return await self._screen_get(web_request)

    async def _screen_get(self, web_request: WebRequest) -> Dict[str, Any]:
        rc, out, _ = await self._screen("status")
        if rc != 0:
            return {"screen": False, "rotation": 0}
        try:
            return json.loads(out.splitlines()[-1])
        except (ValueError, IndexError):
            return {"screen": False, "rotation": 0}

    async def _screen_set(self, web_request: WebRequest) -> Dict[str, Any]:
        deg = web_request.get_int("rotation")
        if deg not in (0, 90, 180, 270):
            raise self.server.error("rotation must be 0, 90, 180 or 270", 400)
        rc, out, err = await self._screen("rotate", str(deg))
        if rc != 0:
            msg = (err or out or "exit %d" % rc).strip().splitlines()[-1]
            raise self.server.error(msg.replace("ravenos-screen: ", "").strip(), 409)
        return {"screen": True, "rotation": deg}

    # ----- new system parts (§10b, Q382 = 2) -----
    async def _parts(self, *args: str) -> List[Any]:
        if not os.path.exists(PARTS):
            return [127, "", ""]
        proc = await asyncio.create_subprocess_exec(
            "sudo", "-n", PARTS, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate()
        return [proc.returncode, out.decode(errors="replace").strip(), err.decode(errors="replace").strip()]

    async def _parts_get(self, web_request: WebRequest) -> Dict[str, Any]:
        rc, out, err = await self._parts("status")
        if rc == 127:
            return {"parts": False}
        if rc != 0:
            msg = (err or out or "exit %d" % rc).strip().splitlines()[-1]
            raise self.server.error(msg.replace("ravenos-parts: ", "").strip(), 503)
        try:
            return json.loads(out.splitlines()[-1])
        except (ValueError, IndexError):
            raise self.server.error("the system parts' state couldn't be read", 503)

    async def _parts_install(self, web_request: WebRequest) -> Dict[str, Any]:
        rc, out, err = await self._parts("install")
        if rc != 0:
            msg = (err or out or "exit %d" % rc).strip().splitlines()[-1]
            raise self.server.error(msg.replace("ravenos-parts: ", "").strip(), 409)
        return {"started": True}


def load_component(config: ConfigHelper) -> RavenOS:
    return RavenOS(config)

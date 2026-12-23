# RavenOS

The RavenOS config folder for Klipper printers, by **Raven 3D Tech**.

It lives on the printer's Pi at `~/printer_data/config/RavenOS/` and updates from Mainsail's
update page like any other component. The RavenOS Configurator (desktop app, Windows and Linux)
installs it and writes the printer's own files.

| Path | What |
|---|---|
| `ravenos.cfg` | the one file `printer.cfg` includes |
| `macros/` | our own Klipper macros (start/end print, IDEX, VAOC, …) |
| `settings/` | the Configurator's saved settings for this printer, **not in git** |
| `pages/` | our web pages (Realtime Analysis, VAOC, the Configurator link), served by nginx at `/r3dtech/`; built from the RavenOS-Configurator repo (`apps/pi-pages`) |
| `moonraker/update_manager.conf` | the Moonraker update entry the installer adds |

Analysis recordings and `input-shaper.cfg` from the Realtime Analysis page go in `config/Analysis/`, outside
this folder: Moonraker write-protects folders it updates.

Don't edit files in this folder by hand: an update replaces them. Printer-specific changes
go in `printer.cfg` or through the Configurator.

## Versions

Users see version numbers, never commit numbers. Git tags carry them:

| Tag | Meaning | Who sets it |
|---|---|---|
| `vX.Y.Z` | a release | by hand, only when a release is made |
| `vX.Y.Z-dev` | the start of the work towards release `vX.Y.Z` | the developer, right after the previous release |

What a Pi shows (Mainsail's update list keeps its own git form):

| On the Pi | Shown as |
|---|---|
| exactly on `v0.1.0` | `v0.1.0` (release) |
| 3 changes after `v0.1.0-dev` | `v0.1.0-dev.3` (internal) |
| 3 changes after `v0.1.0` with no new `-dev` tag yet | `v0.1.0+3` (internal) |
| no tag at all | `internal build` |

Only a plain `vX.Y.Z` is a release; anything with `-dev` or `+` is internal. The rules live in
`scripts/ravenos-login.sh` (login banner) and r3dtech-tools `packages/core/src/ravenos-version.ts` (pages).

## Licence

GPL-3.0-or-later, see [LICENSE](LICENSE). Copyright (C) 2026 ECOM Extensions Pty Ltd.

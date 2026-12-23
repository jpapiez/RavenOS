<p align="center"><img src="https://raw.githubusercontent.com/Raven3DTech/RavenOS-Configurator/main/docs/readme/banner.png" alt="RavenOS" width="900"></p>

<p align="center">
  <a href="https://github.com/Raven3DTech/RavenOS-Configurator/releases/latest"><b>📥 Download the app</b></a> ·
  <a href="https://raven3dtech.github.io/"><b>📖 User guide</b></a> ·
  <a href="https://discord.gg/Udsu4x6rMU"><b>💬 Discord</b></a> ·
  <a href="https://github.com/Raven3DTech/RavenOS-Configurator"><b>💻 RavenOS Configurator (desktop app)</b></a>
</p>

# RavenOS

**The printer side of RavenOS: our Klipper macros and our extra pages in Mainsail, for Klipper printers of any brand.**

This folder lives on the printer's Raspberry Pi at `~/printer_data/config/RavenOS/`. You don't install it by hand: the **[RavenOS Configurator](https://github.com/Raven3DTech/RavenOS-Configurator)** (desktop app for Windows and Linux) puts it on the Pi with only the parts your printer needs. After that it updates from Mainsail's update page, like Klipper and Moonraker do.

## RavenOS in three parts

| Part | Where it runs | What it does |
|---|---|---|
| **[RavenOS Configurator](https://github.com/Raven3DTech/RavenOS-Configurator)** | Your Windows or Linux PC | Writes the Pi's drive, flashes the boards, writes the printer's config |
| **RavenOS** (this repo) | The printer's Raspberry Pi | The macros the printer runs and the extra pages in Mainsail |
| **[User guide](https://raven3dtech.github.io/)** | Your browser | Every step explained, with pictures |

RavenOS runs on **mainline Klipper**, Moonraker and Mainsail, straight from their own projects. It adds to them and changes none of their code.

## What you get on the printer

### Macros for every normal job
- **Print start and end** that home, heat, level, mesh and prime in the right order, with your own extra steps where you want them
- **Slicer-ready:** start lines for PrusaSlicer, SuperSlicer, OrcaSlicer, Cura and Simplify3D in the [guide](https://raven3dtech.github.io/print/slicer/)
- **Filament** load, unload and change, **pause and resume**, parking
- **Beacon probe:** calibration, true zero, nozzle-growth correction
- **Heat soak**, priming, nozzle brush, chamber heater and lights (only if your printer has them)
- **IDEX:** two independent toolheads with copy and mirror modes, on mainline Klipper

All macros are explained in the guide: [How the macros work](https://raven3dtech.github.io/macros/how-macros-work/).

### Extra pages in Mainsail's sidebar

| Page | What it does |
|---|---|
| **VAOC** | A camera under the nozzles finds the IDEX offset between T0 and T1 by itself, to a few hundredths of a millimetre |
| **Realtime Analysis** | Live accelerometer graphs, belt comparison and input shaper, saved straight to your config |
| **Flash boards** | Re-flashes your boards after a Klipper update, only the ones that need it |
| **System safety** | A safety copy of the system and a way back |
| **Configurator** | Opens the desktop app on your PC with this printer already loaded |

<img src="https://raw.githubusercontent.com/Raven3DTech/RavenOS-Configurator/main/docs/readme/vaoc.png" alt="VAOC: the camera finds the nozzle centre" width="900">

*VAOC auto align: the camera found T0's nozzle centre; T1 comes next.*

<img src="https://raw.githubusercontent.com/Raven3DTech/RavenOS-Configurator/main/docs/readme/skew.png" alt="Skew calibration form" width="360">

*Skew calibration: measure a printed square, and RavenOS works out the correction.*

## Why RavenOS

- **Only what your printer has:** the Pi gets the macros and settings for its own parts, nothing else.
- **Your changes are safe:** printer-specific changes go in `printer.cfg` or through the Configurator, and an update never overwrites them.
- **One update page:** Klipper, Moonraker, Mainsail and RavenOS all update from Mainsail.
- **Any brand:** Rat Rig, Voron, VzBot, Prusa and more through our open printer library.

---

## What's in this folder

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
`scripts/ravenos-login.sh` (login banner) and the RavenOS-Configurator's `packages/core/src/ravenos-version.ts` (pages).

## Licence

GPL-3.0-or-later, see [LICENSE](LICENSE). Copyright (C) 2026 ECOM Extensions Pty Ltd.

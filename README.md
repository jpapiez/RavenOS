<p align="center"><img src="https://raven3dtech.github.io/readme/banner.png" alt="RavenOS: Klipper set up in 10 steps" width="900"></p>

<p align="center">
  <a href="https://github.com/Raven3DTech/RavenOS/releases/latest"><b>📥 Download</b></a> ·
  <a href="https://raven3dtech.github.io/"><b>📖 User guide</b></a> ·
  <a href="https://discord.gg/Udsu4x6rMU"><b>💬 Discord</b></a>
</p>

# RavenOS

**A free app for Windows and Linux that sets up Klipper on your 3D printer from start to finish, and the macros and Mainsail pages your printer runs afterwards.**

You plug your Pi's SD card or SSD into your computer and follow the 10 steps of the **RavenOS Configurator**. The app writes the drive, waits for the Pi to start, finds your boards, flashes them and writes a working `printer.cfg`. At the end you open Mainsail and your printer is ready to home.

No command line, no copying config snippets from forums, no guessing pin names.

## Download

| Your computer | File |
|---|---|
| Windows 10 / 11 | `ravenos-x.y.z-setup.exe` (signed by ECOM Extensions Pty Ltd) |
| Ubuntu, Debian, Linux Mint | `ravenos-x.y.z-amd64.deb` |
| Any other Linux | `ravenos-x.y.z-x86_64.AppImage` |

Get them from **[Releases](https://github.com/Raven3DTech/RavenOS/releases/latest)**. Step by step: [Install the app](https://raven3dtech.github.io/start/install-the-app/). The app tells you when a new version is out.

This is a first release. It has been tested on our own Rat Rig printers, but your setup will find things we haven't. Please tell us: open an [issue](https://github.com/Raven3DTech/RavenOS/issues) or post on [Discord](https://discord.gg/Udsu4x6rMU).

## RavenOS in three parts

| Part | Where it runs | What it does |
|---|---|---|
| **RavenOS app** with the **RavenOS Configurator** | Your Windows or Linux PC | Writes the Pi's drive, flashes the boards, writes the printer's config |
| **RavenOS on the printer** (the files in this repo) | The printer's Raspberry Pi | The macros the printer runs and the extra pages in Mainsail. Updates from Mainsail |
| **[User guide](https://raven3dtech.github.io/)** | Your browser | Every step explained, with pictures |

RavenOS runs on **mainline Klipper**, Moonraker and Mainsail, straight from their own projects. It adds to them and changes none of their code.

## How the Configurator works

### 1. Choose what to build
Pick your Raspberry Pi (Pi 3, Pi 4, Pi 5, CM4, CM5) and RavenOS. Then choose USB, CAN or both, your screen, camera, Wi-Fi and login.

<img src="https://raven3dtech.github.io/readme/step1-start.png" alt="Step 1: what do you want to do" width="800">

### 2. Write the drive
The app downloads the **official Raspberry Pi OS**, checks it against Raspberry Pi's published checksum, adds your choices and writes it. It reads everything back to verify. If the drive already holds a printer, it offers a backup first.

<img src="https://raven3dtech.github.io/readme/write-progress.png" alt="Step 6: building and writing the drive" width="700">

### 3. Pick your printer
Put the drive in the Pi and switch it on. The app finds it on your network. Then pick your printer from our library: Rat Rig V-Core 4.1 / 4 / 3 (standard, Hybrid and IDEX), V-Minion, Voron, VzBot, Prusa and more.

<img src="https://raven3dtech.github.io/readme/printer.png" alt="Choose your printer from the library" width="700">

### 4. Boards found and flashed
The app scans the Pi for controller boards and toolboards and names each one. Over USB or CAN, it builds and flashes Klipper for every board, using Katapult where it can.

<img src="https://raven3dtech.github.io/readme/main-controller.png" alt="Main controller found and matched" width="700">

### 5. Done
It writes a clean `printer.cfg` for your exact hardware: drivers, motors, probe, toolboards, hotend and add-ons. Then it reboots the printer and checks that Klipper is ready.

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
| **Configurator** | Opens the RavenOS app on your PC with this printer already loaded |

<img src="https://raven3dtech.github.io/readme/vaoc.png" alt="VAOC: the camera finds the nozzle centre" width="900">

*VAOC auto align: the camera found T0's nozzle centre; T1 comes next.*

<img src="https://raven3dtech.github.io/readme/skew.png" alt="Skew calibration form" width="360">

*Skew calibration: measure a printed square, and RavenOS works out the correction.*

## What makes it different

| | Setting up Klipper by hand | RavenOS |
|---|---|---|
| Writing the Pi | Imager, then SSH and install scripts | One app, choices in plain words, verified write |
| Boards | `make menuconfig`, DFU, by hand for each board | Found and flashed from the app, USB or CAN |
| Config | Copy, paste, fix pin names | Written for your exact parts from the library |
| Changes later | Edit config files and hope | Open the app again: "Configurator" in Mainsail's sidebar loads that printer |
| IDEX | Forks or patched Klipper | Our own macros on **mainline Klipper** |
| Updates | Mixed | Klipper, Moonraker, Mainsail and RavenOS all update from Mainsail's update page |

### Also built in
- **Raspberry Pi 5 from day one:** boots from SD card, USB SSD or NVMe.
- **CAN always ready:** move from USB to CAN, or a mix, later without rewriting the drive.
- **Re-flash only when needed:** a Klipper update doesn't mean flashing every board again.
- **Only what your printer has:** the Pi gets the macros and settings for its own parts, nothing else.
- **Your changes are safe:** printer-specific changes go in `printer.cfg` or through the Configurator, and an update never overwrites them.
- **Your choices, no prebuilt image:** official Raspberry Pi OS plus only the parts you pick.
- **Open printer library:** every brand is welcome, and the community can submit printers and boards.
- **A/B upgrades** *(coming soon)*: the new version installs beside the old one, and the Pi goes back by itself if it doesn't start.

## Roadmap

These are coming soon to the RavenOS app.

### RavenOS on Kalico
A RavenOS version on **Kalico**, as well as mainline Klipper, with the RavenOS Configurator and the RavenOS Flashing Tool.

### Standalone RavenOS Configurator
For printers that don't run RavenOS. Use the Configurator on its own with **mainline Klipper** or **Kalico**: pick your printer, flash its boards and get a `printer.cfg` to start with. It never replaces your own `printer.cfg`.

<img src="https://raven3dtech.github.io/readme/roadmap-configurator.png" alt="Standalone RavenOS Configurator, coming soon" width="600">

### Standalone RavenOS Flashing Tool
Easy board flashing for everyone. Only flash a board, over USB, CAN or SD card, for Klipper or Kalico. Everything else on your printer stays as it is.

<img src="https://raven3dtech.github.io/readme/roadmap-flashing-tool.png" alt="Standalone RavenOS Flashing Tool, coming soon" width="600">

### A/B upgrades
The new version installs beside the old one, and the Pi goes back by itself if it doesn't start.

### Intel NUC and x86 PCs
Run RavenOS on an Intel NUC or another x86 mini PC instead of a Raspberry Pi.

### Other host boards
Run RavenOS on other boards with 4 GB or more that run Debian, such as the BTT CB1 and CB2, Orange Pi, Radxa and Fly Pi, using the maker's own Armbian or Debian image.

Ideas or wishes? Tell us on [Discord](https://discord.gg/Udsu4x6rMU) or open an [issue](https://github.com/Raven3DTech/RavenOS/issues).

---

## What's in this repo

These are the files RavenOS puts on the printer's Pi at `~/printer_data/config/RavenOS/`. You don't install them by hand: the app does it, with only the parts your printer needs.

| Path | What |
|---|---|
| `ravenos.cfg` | the one file `printer.cfg` includes |
| `macros/` | our own Klipper macros (start/end print, IDEX, VAOC, …) |
| `settings/` | the Configurator's saved settings for this printer, **not in git** |
| `pages/` | our web pages in Mainsail (Realtime Analysis, VAOC, the Configurator link), served by nginx at `/r3dtech/` |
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

Only a plain `vX.Y.Z` is a release; anything with `-dev` or `+` is internal.

## Thank you, RatOS
RavenOS owes a lot to the **RatOS** team ([Rat-OS](https://github.com/Rat-OS)). Their years of hard work on RatOS showed what a printer OS and a configurator can be, and they were the inspiration for this project.

**Everything in RavenOS is written from scratch:** the app, the RavenOS Configurator, the macros and the scripts on the Pi. No RatOS code is used. The app uses only our own hardware library. Parts of that library started from RatOS's public data (pins, firmware settings, printer facts, measured driver values); details in [THIRD-PARTY.md](THIRD-PARTY.md).

If RatOS helps you, please support the RatOS team directly: [github.com/sponsors/miklschmidt](https://github.com/sponsors/miklschmidt).

Klipper, Moonraker, Mainsail, KlipperScreen and crowsnest always come straight from their own projects. Thank you to all of them.

## Licence

GPL-3.0-or-later, see [LICENSE](LICENSE). Copyright (C) 2026 ECOM Extensions Pty Ltd. Rat Rig and V-Core names and pictures are used with Rat Rig's permission.

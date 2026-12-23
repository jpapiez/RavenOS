# Third-party software

RavenOS is GPL-3.0-or-later (see `LICENSE`). It uses the software below; each keeps its own licence and copyright.

## In this repo

| Project | Licence | Where | How we use it |
|---|---|---|---|
| Klipper `kinematics/hybrid_corexy.py` | GPL-3.0 | https://github.com/Klipper3d/klipper | `klippy/kinematics/raven_hybrid_corexy.py`: mainline Klipper's file plus one option; its copyright line is kept |
| uPlot 1.6.32 | MIT | https://github.com/leeoniya/uPlot | bundled in `pages/assets/main-*.js` for the charts on the Realtime Analysis page |

## Installed on the Pi from their own repos (not copied here)

| Project | Licence | Where | How we use it |
|---|---|---|---|
| Klipper | GPL-3.0 | https://github.com/Klipper3d/klipper | the printer firmware and host |
| Moonraker | GPL-3.0 | https://github.com/Arksine/moonraker | API server; `moonraker/ravenos.py` is our component for it |
| Klipper TMC Autotune | GPL-3.0 | https://github.com/andrewmcgr/klipper_tmc_autotune | linked into Klipper by `scripts/klipper-plugins.sh` |
| TMC-4671 | GPL-3.0 | https://github.com/andrewmcgr/tmc-4671 | linked into Klipper by `scripts/klipper-plugins.sh` where a motor uses it |
| KlipperScreen | AGPL-3.0 | https://github.com/KlipperScreen/KlipperScreen | touchscreen interface, installed from upstream when picked |
| Moonraker Timelapse | GPL-3.0 | https://github.com/mainsail-crew/moonraker-timelapse | timelapse, installed from upstream unless switched off |
| Beacon Klipper | GPL-3.0 | https://github.com/beacon3d/beacon_klipper | Beacon probe plugin, cloned and linked into Klipper by `scripts/ravenos-addon.sh` when the printer has a Beacon |
| Cartographer3D Plugin | GPL-3.0 | https://github.com/Cartographer3D/cartographer3d-plugin | Cartographer probe plugin, installed from PyPI into Klipper's Python by `scripts/ravenos-addon.sh` when the printer has a Cartographer |

## The RavenOS app

The app's full list (every package with its version and licence, and the tools it ships) is installed with the app as `THIRD-PARTY.md`, next to the program.

No code from the RatOS configurator is used in RavenOS (its code has no licence), and the app downloads nothing from it. Our hardware library and some pictures started from its public data:

- **Hardware library:** many boards, printers and parts were first filled in from RatOS's data (pins, firmware settings, sizes, limits), then checked against the makers' own documents and written in our own format. The texts (BOOT steps, flash notes, motor and printer descriptions) are our own.
- **Printer facts:** which motors run reversed, the IDEX safe distance and which end each axis homes at, per RatOS printer, read from RatOS configurator v2.1.x's printer templates and written down in our own format.
- **Measured driver values:** per motor, the driver settings and currents RatOS's configurator lists. Numbers only, in our own format; a maker's published values replace them when we have them. Credit: the RatOS project (https://github.com/Rat-OS/RatOS-configurator).
- **Printer pictures:** 17 printer pictures come from RatOS's printer library. Rat Rig gave its printer files to the community as open source, and gave written permission for the V-Core 4/4.1 configs, names and pictures.
- **Board pictures and drawings:** from the board makers' and resellers' own public product pictures, manuals and repositories.
- **Printer cover pictures** (11 printers): unchanged 150 px PNGs from OrcaSlicer (AGPL-3.0, https://github.com/SoftFever/OrcaSlicer), only to show which printer is meant.

Thank you to all the printer makers and their open-source communities. Printer, board and part names belong to their makers; we use them to say what works with RavenOS.

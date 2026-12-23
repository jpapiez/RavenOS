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

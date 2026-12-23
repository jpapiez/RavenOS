# RavenOS macros

Our own Klipper macros, written new from Klipper's documentation. GPL-3.0-or-later.
They use the usual setting names and command names, so printer.cfg lines and slicer profiles from an older setup keep working.

| File | Macros |
|---|---|
| `print.cfg` | `START_PRINT`, `END_PRINT`, `PAUSE` / `RESUME` / `CANCEL_PRINT` |
| `slicer.cfg` | what slicer profiles send besides that: `_ON_LAYER_CHANGE`, `START_FEATURE` / `END_FEATURE`, `M601`, older SuperSlicer profiles' extrusion line |
| `user-steps.cfg` | your own steps during print start, print end and idle timeout (`_USER_…`, at fixed moments): fill them in printer.cfg |
| `heat-soak.cfg` | the heat soak switch at print start, fixed or adaptive (Beacon); `USE_ADAPTIVE_HEATSOAK`, `USE_FIXED_HEATSOAK`, `USE_NO_HEATSOAK`, `HEATSOAK_SETTINGS`, `RESET_HEATSOAK_SETTINGS` |
| `homing.cfg` | `[homing_override]`: X, Y (endstop or sensorless), then Z at the bed centre (the probe over the centre when it's the Z endstop); `_RAVEN_LEVEL` (Z tilt / QGL) |
| `temperature.cfg` | `M104`, `M109`, `SET_HEATER_TEMPERATURE`, `TEMPERATURE_WAIT`: `temperature_offset`, both tools in copy/mirror, a waiting IDEX tool stays at standby |
| `commands.cfg` | `PID_CALIBRATE_HOTEND` / `_BED`, `INITIALIZE_PA_TUNING`, `MAYBE_HOME`, `CALIBRATE_ADAPTIVE_MESH`, `PROBE_FOR_PRIMING`, `PRIME_BLOB`, `SET_CENTER_KINEMATIC_POSITION` (tests only) |
| `led.cfg` | status colours of the toolhead LEDs `nozzle_led_t0` / `nozzle_led_t1`, see below |
| `park.cfg` | `PARK POSITION=front\|back\|center`, `_RAVEN_PARK`, `_RAVEN_TRAVEL` |
| `mesh.cfg` | `_RAVEN_MESH`: adaptive mesh from the slicer's object labels or the print area |
| `priming.cfg` | `primeblob` or `primeline`, never on the print; the probe measures the bed's height there when the mesh covers only the print |
| `filament.cfg` | `LOAD_FILAMENT`, `UNLOAD_FILAMENT`, `COLD_PULL` (cleans the nozzle), `M600`, what the filament sensors call |
| `beacon.cfg` | Beacon only: `BEACON_RAVENOS_CALIBRATE` and its single steps, see below; contact "true zero" at print start (tip clean, nozzle touch, mesh zeroed there), nozzle growth with temperature; wraps `M104` / `M109` / `SET_HEATER_TEMPERATURE` (no change on other printers) |
| `brush.cfg` | nozzle brush, off unless `nozzle_wipe_enable`: `NOZZLE_WIPE [TOOL=]`; `START_PRINT` wipes before the Z touch and before printing. Fill in `[gcode_macro _RAVEN_WIPE_CONFIG]` first (every position starts empty) |
| `chamber.cfg` | `CHAMBER_FILTER_ON` / `CHAMBER_FILTER_OFF`, the filter's print start/end hooks |
| `chamber-heater.cfg` | chamber heater, off unless `chamber_heater_enable`: preheat at `START_PRINT` when the slicer sends `CHAMBER_TEMP`; `CHAMBER_HEATER_ON` / `CHAMBER_HEATER_OFF`, `PID_CALIBRATE_CHAMBER_HEATER` |
| `settings.cfg` | `[gcode_macro RavenOS]`: every print choice with its default. Run `RAVENOS` to list them |
| `idex/idex.cfg` | IDEX only: `T0` / `T1`, `IDEX_SINGLE` / `IDEX_COPY` / `IDEX_MIRROR`, `PARK_TOOLHEAD`, `JOIN_SPOOLS`, `REMAP_TOOLHEADS`, tool offsets |
| `idex/toolchange.cfg` | IDEX only: the tool change (both carriages at once, standby, wake-up and first-use purge, last-use switch-off) |
| `idex/print.cfg` | IDEX only: what `START_PRINT` / `END_PRINT` add (mode, which tools heat, copy/mirror checks, priming per tool) |
| `idex/vaoc.cfg` | IDEX + VAOC only: the VAOC page's macros (`RAVEN_VAOC_*`): X/Y offset by hand, Z offset and nozzle growth on the VAOC switch |
| `idex/idex-overrides.cfg` | IDEX only: `M106` / `M107` on the active tool's part fan, `SET_PRESSURE_ADVANCE` for both tools in copy/mirror |

The `idex/` files are loaded only on IDEX printers (RavenOS.cfg includes them).

## Changing a print choice

Don't edit these files: updates replace them. Put the section in your `printer.cfg`, below the RavenOS include, with
only the lines you want different. Klipper merges the two and yours wins:

```
[gcode_macro RavenOS]
variable_nozzle_priming: "primeline"
variable_end_print_park_in: "front"
```

Coming from an older setup: copy your `variable_…` lines into `[gcode_macro RavenOS]` as they are.
Lines from `[gcode_macro T0]` go there too on a single-tool printer; on an IDEX they stay under `T0` / `T1`.
`variable_auto_z_offset_calibration` from `[gcode_macro _VAOC]` goes to `[gcode_macro RavenOS]`. Don't copy a `[gcode_macro T0]` (single tool)
or `[gcode_macro _VAOC]` with only `variable_…` lines: Klipper won't start. The Configurator does all this by itself when it takes over an older `printer.cfg`.

### Nozzle brush

Off by default. RavenOS can't know where a brush is, so every position in `brush.cfg` starts empty. With the switch on
and a value still empty, `START_PRINT` stops before anything moves and names the setting. Your values go in
`printer.cfg`, below the RavenOS include (the Configurator writes them there), never in `brush.cfg`: updates replace it.

```
[gcode_macro RavenOS]
variable_nozzle_wipe_enable: True

[gcode_macro _RAVEN_WIPE_CONFIG]
variable_scrub_pattern: "x"        # "x", "y" or "zigzag"
variable_t0_x_start: -49           # the printer's own coordinates (no tool offset): the brush is fixed to the frame
variable_t0_x_end: -18
variable_t0_y_start: 5
variable_t0_y_end: 5
variable_t1_x_start: 542           # IDEX only
variable_t1_x_end: 510
variable_t1_y_start: 5
variable_t1_y_end: 5
variable_z_safe_height: 20         # Z to and from the brush
variable_z_scrub_height: 5         # Z while wiping (bed moves in Z: only keeps the bed clear; bed slinger: depth in the brush)
variable_scrub_speed: 6000         # mm/min, used as entered
variable_scrub_temp: 150           # °C (default 150)
variable_scrub_count: 10           # passes (default 10)
```

`START_PRINT` then wipes twice. Each time, the nozzle heats to `scrub_temp` at the bed centre first.
- Before the nozzle touches anything to find Z (Beacon true zero, IDEX VAOC switch): the tools that touch.
- Before the nozzle heats to print temperature and primes: the tools the print uses.

`NOZZLE_WIPE [TOOL=0|1]` wipes by hand. The name isn't `_NOZZLE_SCRUB_CONFIG` on purpose: brush files from older setups
use that name, and it keeps working from `_USER_START_PRINT_BEFORE_HOMING` with the switch off.

### Chamber heater

Off by default, and RavenOS sells or wires no heater: its wiring, fusing and safety are yours. The Configurator writes a
commented block above the brush block in `printer.cfg`: only the `[gcode_macro RavenOS]` choices. The heater's own sections are yours, with these names:
`[temperature_sensor chamber]`, `[heater_generic chamber_heater]` + `[heater_fan chamber_heater_fan]`,
`[output_pin chamber_heater_pin]`, `[fan_generic chamber_heater_extra_fan]`.

- No heater section: the bed at `chamber_heater_bed_temp` heats the chamber.
- `[heater_generic chamber_heater]`: a heater Klipper controls (preheats at `chamber_heater_preheating_temp`, then the
  chamber target + `chamber_heater_heating_temp_offset`). Tune it with `PID_CALIBRATE_CHAMBER_HEATER`.
- `[output_pin chamber_heater_pin]`: an external heater on a relay.
- `[temperature_sensor chamber]` (optional): what's waited on, and what holds the temperature during the print
  (every 5 s). Without it the nozzle thermistor is waited on and nothing holds.

When the slicer sends `CHAMBER_TEMP`, `START_PRINT` (after homing): filter on, toolhead to Z 100 / Y 0 with the part
fan stirring, bed and heater on, waits, homes Z again (the frame grew), then your `_USER_START_PRINT_HEAT_CHAMBER`.
Off at the end of every print. `BEACON_CREATE_SCAN_COMPENSATION_MESH` and `BEACON_FINAL_CALIBRATION` take
`CHAMBER_TEMP=` too. In Mainsail the Chamber group gets the heater buttons while the switch is on.

### Beacon

Clean the nozzle, take the filament out and run `BEACON_RAVENOS_CALIBRATE`. It homes by nozzle touch, levels, tests how well the Beacon
feels the touch, measures how much the nozzle grows with heat (up to 250 °C, on the bed), makes the scan compensation mesh
(below; a long step: the bed at 85 °C, about 1 touch and 1 scan every 10 mm), then saves and restarts Klipper.
With a VAOC switch the growth is measured there instead (VAOC page). If a step fails, nothing is saved to `printer.cfg` and the heaters go off.

| Single step | |
|---|---|
| `BEACON_INITIAL_CALIBRATION` | first touch and model; then `SAVE_CONFIG`. Homing without a model offers it in a box, which also saves |
| `BEACON_POKE_TEST` | average latency of 5 touches, lower is better. The full calibration stops above 6 |
| `BEACON_CALIBRATE_NOZZLE_TEMP_OFFSET` | nozzle growth per 100 °C; saved at once |
| `BEACON_FINAL_CALIBRATION BED_TEMP=85` | model with a hot bed, only needed when print start doesn't make a new one |
| `BEACON_CREATE_SCAN_COMPENSATION_MESH BED_TEMP=85` | scan compensation mesh for that bed temperature; then `SAVE_CONFIG`. Make one per bed temperature you print at often |
| `BEACON_MEASURE_BEACON_OFFSET` | touch minus scan at 9 spots against the middle: says whether scan compensation is needed |
| `_TEST_COMPENSATION_MESH_AUTO_SELECTION BED_TEMP=60` | which compensation mesh a print at that bed temperature would use |

**Scan compensation:** on some sheets (textured, magnets under the sheet) the Beacon's scan sees the bed a little higher or lower than
the nozzle. The compensation mesh holds that difference and is added to every Beacon scan at print start. While it's on
(`variable_beacon_scan_compensation_enable: True`, the default) a print only starts once one exists. The one made at the closest bed
temperature is used; more than 15 °C away gives a warning (`variable_beacon_scan_compensation_bed_temp_mismatch_is_error: True` stops
instead). Compensation meshes from an older setup are used as well. Nothing is saved when more than 20 % of the touches had to be done again
or two neighbouring points differ by more than 0.3 mm (a dirty nozzle or a lifted sheet): `[raven_scan_comp]` `max_retried` / `max_jump`.

**True zero correction:** a nozzle touch at one spot repeats well, but on a textured sheet a spot 1 mm away can read up to 0.1 mm
differently. After the touch at print start the nozzle touches 6 more spots right next to it; touches more than 0.075 mm high or
0.15 mm low are thrown away and replaced (10 at most), and the mean of the 3 lowest values corrects Z 0. It shows as part of the Z
offset and goes when Z is homed again. With the touch at print start off, the homing touch gets it instead; calibrations never do.
On whenever a Beacon is set up; to turn it off add `[raven_true_zero]` with `disabled: True` to printer.cfg. Same settings:
`z_rejection_threshold`, `low_z_rejection_threshold`, `max_retries`, `sampling_strategy`, `use_error_corrected_probing`.

**Z offset:** adjust it during a print, then press SAVE in Mainsail's Z offset box (`Z_OFFSET_APPLY_PROBE`) and run `SAVE_CONFIG` after the print.
Every print then gets it. Only your own change is saved, not the nozzle growth, T1's offset or the true zero correction.
`Z_OFFSET_APPLY_PROBE CLEAR=1` removes it.

**Nozzle touch instead of scanning** is off by default, because touches vary a lot on textured sheets: `variable_beacon_contact_z_homing`,
`variable_beacon_contact_bed_mesh`, `variable_beacon_contact_z_tilt_adjust` (all `True` / `False`).

### IDEX: which tool probes

Homing, levelling and the mesh always use the tool with the probe (`variable_default_toolhead`), also when the other one was active.
Copy or mirror mode comes back afterwards. `PROBE` and the like stop with a message instead.

### Homing order

The Configurator writes your printer's usual order. To change it:

```
[gcode_macro RavenOS]
variable_home_y_first: False
```

**A filament cutter that is pressed against the frame:** make sure the toolhead can't hit it while Y homes.

### Toolhead LEDs

Add your LED with this name; the colours are the `led_status_…` settings:

```
[neopixel nozzle_led_t0]
pin: toolboard_t0:PB5
chain_count: 2
color_order: GRB
```

A plain on/off LED (one pin, no colours) works with the same name, as an `[output_pin]` or a `[led]` with only `white_pin`:

```
[output_pin nozzle_led_t0]
pin: toolboard_t0:PA8
```

It is on while the printer works (also when it shows an error) and off when idle, in standby or with the motors off. On an IDEX
the parked tool's LED goes off.

Any other LED: fill in `[gcode_macro _USER_LED_SET]`, it gets `TOOLHEAD`, `R`, `G` and `B` (0 to 1) at every change.

### No copy, mirror or T1 print before VAOC (IDEX with a VAOC camera)

`IDEX_COPY`, `IDEX_MIRROR` and every print that uses T1 first check that VAOC is done: X/Y, and with a VAOC switch the height too. If not, nothing
heats or moves, the print is cancelled, and a box offers to do VAOC now. Yes homes the printer and opens the VAOC page. Kept in
`ravenos-variables.cfg` as `vaoc_xy_done` and `vaoc_z_done`; Reset on the VAOC page clears both. Offsets saved before this check existed count as done.

### T1's height before a print (IDEX with a VAOC switch)

Before a print that uses T1 (not copy or mirror), both nozzles press the VAOC switch at the preheat temperature and T1's Z offset is updated.
It needs the switch centres and one Get Z-offset from the VAOC page. The print stops when the result is more than 0.2 mm away from the last one:
usually there is plastic on a nozzle. `variable_auto_z_offset_calibration: False` switches it off.

## Sensorless homing: tune it before the first print

Without an endstop the driver has to feel the end of the axis. How well that works depends on the motors, belts and friction, so the
values the Configurator writes are only a start. Stay at the printer with a hand on the power switch.

1. The driver's DIAG pin must reach the board: jumper fitted where the board has one, and the pin on the driver not cut or bent.
2. Move the toolhead to the middle by hand and run `G28 X`.
3. It stops too early, or "homes" without moving: less sensitive. It knocks against the end and doesn't stop: more sensitive, or less current.
4. Run `G28 X` ten times from different places. Only when all ten stop at the end, do the same with `G28 Y`.

Your values go in `printer.cfg`, then restart Klipper:

```
[gcode_macro RavenOS]
variable_sensorless_x_current: 0.7

# TMC2209: 0 to 255, higher = more sensitive
[autotune_tmc stepper_x]
sg4_thrs: 110

# TMC5160, TMC2240, TMC2130: -64 to 63, lower = more sensitive
[autotune_tmc stepper_x]
sgt: 2
```

A motor without an `[autotune_tmc]` section in `RavenOS.cfg` has the value in its driver section instead: `driver_SGTHRS` in
`[tmc2209 stepper_x]`, or `driver_SGT` in `[tmc5160 stepper_x]` and the others.

More: https://www.klipper3d.org/TMC_Drivers.html#sensorless-homing

## Heat soak

Switch `heat_soak` on in Mainsail (Miscellaneous) or KlipperScreen (Pins), and every print waits once the bed is hot, before it levels
and meshes. It stays on or off until you change it, also after a power off. Switch it off during the wait and the print goes on.

The wait is 15 minutes. For another time, in seconds:

```
[gcode_macro RavenOS]
variable_bed_heat_soak_time: 1200
```

`USE_FIXED_HEATSOAK DURATION=30` switches it on with 30 minutes until Klipper restarts, `USE_NO_HEATSOAK` switches it off.

### Adaptive heat soak (Beacon)

With a Beacon the switch starts on and the wait is adaptive instead of a fixed time. The nozzle waits 2 mm over the bed while the
Beacon measures how fast the bed still moves and how quickly that slows down on your printer. From that it works out how much
the bed will still move during your first layer, and the print goes on once that is small enough for the layer quality you
picked (for at least 2 minutes in a row). A warm printer goes on after about 7 minutes. The screen shows "Heat soak: 42 %",
the console every minute how fast the bed moves and how much is still to come.

| Setting in `[gcode_macro RavenOS]` | Default | |
|---|---|---|
| `variable_beacon_adaptive_heat_soak` | True | False = the fixed time instead |
| `variable_beacon_adaptive_heat_soak_layer_quality` | 3 | how much the bed may still move during the first layer: 1 rough 150 µm, 2 draft 100, 3 normal 50, 4 high 20, 5 maximum 10 |
| `variable_beacon_adaptive_heat_soak_maximum_first_layer_duration` | 1800 | s, your longest first layer; longer = longer soak |
| `variable_beacon_adaptive_heat_soak_min_wait` | 0 | s, wait at least this long |
| `variable_beacon_adaptive_heat_soak_max_wait` | 5400 | s, go on after this long, settled or not |
| `variable_beacon_adaptive_heat_soak_extra_wait_after_completion` | 0 | s more once settled (very stiff gantries) |

`USE_ADAPTIVE_HEATSOAK QUALITY=4 FIRST_LAYER_DURATION=20` (minutes) changes it until Klipper restarts. Quality 5 needs a quiet
printer: when the Beacon can't tell 10 µm from noise (fans, air), the soak runs until the maximum wait. The Beacon calibrations
(model at bed temperature, scan compensation) only wait for a steady bed: under 100 nm/s.

For a measurement of your printer, `BEACON_WAIT_FOR_PRINTER_HEAT_SOAK LOG=1` writes every second to a file in `/tmp`.

**Not yet measured on a real printer.** The adaptive heat soak has started, read a real Beacon and stopped cleanly when the
switch went off, but it hasn't run a full soak on a real printer yet. Its numbers come from tests on made-up heating
curves. If it waits much longer or shorter than you expect, `USE_FIXED_HEATSOAK` (or `variable_beacon_adaptive_heat_soak:
False`) goes back to the fixed time. The maximum wait (90 min by default) always ends it. A `LOG=1` file from your printer
helps us check the numbers: share it on the Discord.

## Set up your slicer

RavenOS reads the values your slicer sends; you set them up in the slicer yourself. A profile made for Rat Rig printers already has them
and needs no change. For a new profile, replace the slicer's whole start G-code with the lines for your slicer.

Timelapse: every RavenOS printer has moonraker-timelapse, so the `TIMELAPSE_TAKE_FRAME` line that many profiles send on every
layer takes a frame (it needs a camera; turn timelapse on or off in Mainsail's Timelapse settings).

### Start G-code, single tool

**PrusaSlicer**

```
START_PRINT EXTRUDER_TEMP={first_layer_temperature[0]} EXTRUDER_OTHER_LAYER_TEMP={temperature[0]} BED_TEMP=[first_layer_bed_temperature] START_CHAMBER_TEMP=[chamber_temperature] CHAMBER_TEMP=[chamber_temperature] TOTAL_LAYER_COUNT={total_layer_count} X0={first_layer_print_min[0]} Y0={first_layer_print_min[1]} X1={first_layer_print_max[0]} Y1={first_layer_print_max[1]}
```

**SuperSlicer**

```
G90
G21
SET_GCODE_VARIABLE MACRO="START_PRINT" variable="relative_extrusion" VALUE="True"
START_PRINT EXTRUDER_TEMP={first_layer_temperature[0]} EXTRUDER_OTHER_LAYER_TEMP={temperature[0]} BED_TEMP=[first_layer_bed_temperature] CHAMBER_TEMP=[chamber_temperature] TOTAL_LAYER_COUNT={total_layer_count} X0={first_layer_print_min[0]} Y0={first_layer_print_min[1]} X1={first_layer_print_max[0]} Y1={first_layer_print_max[1]}
```

**OrcaSlicer**

```
START_PRINT EXTRUDER_TEMP={first_layer_temperature[0]} EXTRUDER_OTHER_LAYER_TEMP={nozzle_temperature[0]} BED_TEMP=[bed_temperature_initial_layer_single] CHAMBER_TEMP={overall_chamber_temperature} TOTAL_LAYER_COUNT={total_layer_count} X0={adaptive_bed_mesh_min[0]} Y0={adaptive_bed_mesh_min[1]} X1={adaptive_bed_mesh_max[0]} Y1={adaptive_bed_mesh_max[1]}
```

**Cura**

```
START_PRINT EXTRUDER_TEMP={material_print_temperature_layer_0} BED_TEMP={material_bed_temperature_layer_0} X0=%MINX% Y0=%MINY% X1=%MAXX% Y1=%MAXY%
```

**Simplify3D**

```
START_PRINT EXTRUDER_TEMP=[extruder0_temperature] BED_TEMP=[bed0_temperature] X0=[build_min_x] Y0=[build_min_y] X1=[build_max_x] Y1=[build_max_y]
```

**IdeaMaker**

```
START_PRINT EXTRUDER_TEMP={temperature_extruder1} BED_TEMP={temperature_heatbed} X0={print_pos_min_x} Y0={print_pos_min_y} X1={print_pos_max_x} Y1={print_pos_max_y}
```

Cura only fills in the print area with a "Mesh Print Size" post-processing script. Without it the
whole bed is meshed, unless the file has object labels.

### Start G-code, IDEX (PrusaSlicer, SuperSlicer and OrcaSlicer only)

**PrusaSlicer**

```
START_PRINT EXTRUDER_TEMP={first_layer_temperature[0]},{first_layer_temperature[1]} EXTRUDER_OTHER_LAYER_TEMP={temperature[0]},{temperature[1]} BED_TEMP=[first_layer_bed_temperature] START_CHAMBER_TEMP=[chamber_temperature] CHAMBER_TEMP=[chamber_temperature] INITIAL_TOOL={initial_tool} TOTAL_LAYER_COUNT={total_layer_count} X0={first_layer_print_min[0]} Y0={first_layer_print_min[1]} X1={first_layer_print_max[0]} Y1={first_layer_print_max[1]}
```

**SuperSlicer**

```
G90
G21
SET_GCODE_VARIABLE MACRO="START_PRINT" variable="relative_extrusion" VALUE="True"
START_PRINT EXTRUDER_TEMP={first_layer_temperature[0]},{first_layer_temperature[1]} EXTRUDER_OTHER_LAYER_TEMP={temperature[0]},{temperature[1]} BED_TEMP=[first_layer_bed_temperature] START_CHAMBER_TEMP=[chamber_minimal_temperature] CHAMBER_TEMP=[chamber_temperature] INITIAL_TOOL={initial_tool} TOTAL_LAYER_COUNT={total_layer_count} X0={first_layer_print_min[0]} Y0={first_layer_print_min[1]} X1={first_layer_print_max[0]} Y1={first_layer_print_max[1]}
```

**OrcaSlicer**

```
START_PRINT EXTRUDER_TEMP={first_layer_temperature[0]},{first_layer_temperature[1]} EXTRUDER_OTHER_LAYER_TEMP={nozzle_temperature[0]},{nozzle_temperature[1]} BED_TEMP=[bed_temperature_initial_layer_single] CHAMBER_TEMP={overall_chamber_temperature} INITIAL_TOOL={initial_tool} TOTAL_LAYER_COUNT={total_layer_count} X0={adaptive_bed_mesh_min[0]} Y0={adaptive_bed_mesh_min[1]} X1={adaptive_bed_mesh_max[0]} Y1={adaptive_bed_mesh_max[1]}
```

### The other fields

| Field | G-code |
|---|---|
| End | `END_PRINT` |
| After layer change (PrusaSlicer, SuperSlicer, OrcaSlicer) | `G92 E0`, then on its own line `_ON_LAYER_CHANGE LAYER={layer_num + 1}` |
| Tool change, IDEX | PrusaSlicer, SuperSlicer: `T[next_extruder]` · OrcaSlicer: `T{next_extruder}` |
| Between objects | `G92 E0` |
| Pause | `PAUSE` |

### Settings in PrusaSlicer, SuperSlicer and OrcaSlicer

- G-code flavour **Klipper**, **Use relative E distances** on, **arc fitting** off.
- PrusaSlicer: **Emit temperature commands automatically** off. SuperSlicer: **Only custom Start G-Code** on.
- SuperSlicer: keep the `SET_GCODE_VARIABLE` line, or the file prints in the wrong extrusion mode. Another slicer that uses relative
  E distances but sends no `M83` after the start G-code needs `variable_relative_extrusion: True` (see above).

### When a value is missing

| Missing | RavenOS |
|---|---|
| `EXTRUDER_TEMP` | stops before heating or moving |
| `BED_TEMP` | keeps the bed's current target |
| `X0 Y0 X1 Y1` | meshes the labelled objects, else the whole bed |
| `INITIAL_TOOL` (IDEX) | starts with the default tool |
| `TOTAL_LAYER_COUNT` | prints without a layer count |

`CHAMBER_TEMP` heats the chamber only when `chamber_heater_enable` is on (see [Chamber heater](#chamber-heater)). It also runs `[gcode_macro _USER_START_PRINT_HEAT_CHAMBER]`, which you can fill in printer.cfg.

### Copy and mirror, post-processor

Add `IDEX_MODE=copy` or `IDEX_MODE=mirror` in a separate printer profile for copy/mirror prints (it wins over the mode
picked by hand). Uploaded files go through the RavenOS post-processor (`scripts/ravenos-gcode.py`), which adds the
tool-change positions and `TOTAL_TOOLSHIFTS FIRST_X FIRST_Y MIN_X MAX_X USED_TOOLS`.

Checked offline by `tools/macro-check` in the RavenOS Configurator repo (`test_macros.py`, `test_idex.py`).

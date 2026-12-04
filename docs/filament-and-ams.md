# Filament handling and AMS profiles

[← README](../README.md)

The selected Orca Slicer profile must match how filament is physically supplied to the printer.

## Filament temperature swaps

* Be careful when switching from high temperature filaments to lower temperature filaments.
* The cutter can leave high temp filament in the hotend.
* Feeding lower temp filament after that can cause a jam.
* For mixed temperature swaps, manual unload and manual load is the safest method.
* If you manually extract high temp filament that is linked to the QiDi Box, also unload it from the QiDi Box afterward.

## Orca filament-source profiles

Use the printer profile that matches how filament is physically being supplied:

* `AMS MANAGED`: normal QiDi Box / AMS operation. Startup selection, loading, unloading, and tool changes are managed by the AMS workflow.
* `AMS DIRECT`: filament is physically routed through the QiDi Box, but the print uses `AMS=0` and skips AMS startup/tool-change management.
* `EXTERNAL SPOOL`: filament bypasses the QiDi Box and is fed directly from an external spool. This profile uses `AMS=0 SOURCE=EXTERNAL`.

Before using `EXTERNAL SPOOL`, unload the active filament through the QiDi Box unload process. Manually pulling filament out of the toolhead does not clear the Box synchronization state.

As a safety guard, `PRINT_START` refuses an `EXTERNAL SPOOL` print when the enabled QiDi Box still reports a synchronized slot such as `slot0`. `AMS DIRECT` is not blocked by this guard because it intentionally supports single-material printing through the Box without AMS management.

TPU-specific `AMS DIRECT - TPU` and `EXTERNAL SPOOL - TPU` variants keep the existing TPU printer-profile tuning while using the same source behavior described above.

## QiDi Box / AMS notes

* If a spool is unraveling in the QiDi Box AMS, check your rollers.
* QiDi Box essentially ruined one of my spools because a roller was not rolling smoothly.
* I resolved it by swapping rollers around. They pull out easily.

## Saved projects and startup purge safety

The adaptive bed purge (including the endpoint wipe) belongs only in printer Machine start G-code. The shipped filament presets have empty Filament start G-code. Older 3MF projects may embed stale filament settings even after installed presets are updated. The old conditional `filament_extruder_id == initial_tool` also runs on a later return to the initial tool, lowering the nozzle to Z0.28 and potentially colliding with the object.

Before re-slicing an older project, inspect the Advanced > Filament start G-code of every selected filament, including project-specific presets. Remove the old adaptive bed-purge block, retaining unrelated filament-specific commands, and save the corrected project. Confirm that the machine startup contains the single `PLUS4_STARTUP_PURGE_BEGIN` / `PLUS4_STARTUP_PURGE_END` block.

Use [validate-plus4-gcode.py](../Orca_Slicer/validate-plus4-gcode.py) on each newly exported plain-text G-code file before sending it to the printer:

```sh
python3 /absolute/path/to/validate-plus4-gcode.py /absolute/path/to/print.gcode
```

Python 3 is required. Optionally configure the script in the active Orca process preset (Others > Post-processing scripts) with an absolute path, for example `/usr/bin/python3 /absolute/path/to/validate-plus4-gcode.py`. Orca supplies the G-code filename. Verify that the script runs and a nonzero result prevents export/upload in your installed version; saved projects can override process settings, and some sliced-3MF export paths may bypass post-processing. Until verified, export plain G-code and check it manually before upload.

The validator rejects the known duplicate bed-purge signature outside startup, stale filament purge metadata, and missing, duplicated or late startup markers. It is read-only and is not a general collision detector. Never print a rejected file or resume a print that has collided; correct the project and slice again. It does not repair a 3MF, change firmware, or diagnose mechanical cutter failures.

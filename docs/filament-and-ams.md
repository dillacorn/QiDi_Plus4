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

As a safety guard, `PRINT_START` refuses an `EXTERNAL SPOOL` print when saved state indicates a loaded or synchronized slot, an unresolved slot/retry error, or a busy or occupied connected rear hub. Disabling Box management does not bypass this guard. `AMS MANAGED` requires an enabled, available Box with either a clean path or a single consistent synchronized loaded slot. `AMS DIRECT` allows manual routing through the Box but refuses pending recovery, an ambiguous tracked slot, or a busy Box. All managed startups perform the full flush; the old `STARTUP_FLUSH` override and previous-slot shortcut are retired.

Use `EXTERNAL SPOOL - TPU` for flexible filament, routed directly to the extruder without the Box. This retains the TPU-specific tuning and disables the automatic cutter.

## AMS tool-change clearance and XY rehoming

The existing AMS MANAGED printer profile lowers the bed 2 mm before cutting during normal layer-by-layer printing. At layer Z below 5 mm it retains the original 5 mm lift, because the existing purge macro requires current absolute Z >= 5 mm. Sequential prints retain the original 5 mm lift and Z35 purge-area clearance. The end-of-print park and unload clearance are unchanged.

After a normal tool change's cut, unload, reload, purge and wipe, the head clears the purge exit at Y305, stages at X95 Y150, then runs `G28 X Y` (not Z). Positions before and after homing are logged, followed by absolute XYZ and relative extrusion mode. Orca supplies the next print XY and absolute layer Z; the bed returns to printing height without rehoming Z. Rehoming is skipped for sequential prints and above layer Z270 (10 mm below the nominal 280 mm build height).

This behavior is integrated into the existing profile; there is no additional printer preset. No Fluidd changes are included. Use the matching homing override, re-slice saved projects to include the updated tool-change G-code, and observe the first color changes to check clearance and layer alignment. XY homing reestablishes the coordinate reference but does not guarantee that mechanical shifts or homing repeatability errors are resolved. The combined 2 mm lift and XY rehome still require physical validation.

## End-of-print filament policy

| Profile | End of a successful print |
| --- | --- |
| `AMS MANAGED` | Cut and unload the verified final loaded Box slot, then shut down. |
| `AMS DIRECT` | Cut and unload a verified tracked Box slot; with no tracked slot, use cutter-only motion and manually withdraw the upstream filament. |
| `EXTERNAL SPOOL` | Cut only; never drive an AMS feeder. Manually withdraw upstream filament. |
| `EXTERNAL SPOOL - TPU` | Retain filament; no automatic cutter or unload. |

The normal profiles also skip automatic cutting for TPU or insufficient clearance. Never preheat the chamber with retained filament in the PTFE path. Automatic actions require the current print's recorded source, an active unpaused print, a ready hotend, verified park and travel limits, unshifted stock cutter geometry and the matching `_QIDI_FAIL_CLOSED` error handler. For a tracked Box slot, the final logical tool must map to the actual loaded slot; the stock `CUT_FILAMENT T=...` command receives that tool explicitly, as it does during routine tool changes. Legacy or direct-feed files without a final tool parameter may use a unique matching tool-to-slot mapping. An ambiguous mapping, sensor disagreement, busy Box, insufficient clearance or unresolved retry prevents automatic action. No extra cut attempts, motor current changes or forceful retraction are introduced.

A successful unload is verified using fresh Box state; a corroborated historical loaded-slot record is cleared. After stock manual recovery, startup can also clear the specific observed `QDE_004_009_<slot>` retry with a positive multiple of 1000 (observed 1000 and 2000) only if the saved slot states are all normal, the synchronized slot is empty and the last-loaded slot is empty or matches the retry slot, no tool change is pending, the Box is idle and both path sensors plus the Hall reading agree. The Hall reading can be inactive and is corroboration only. Unknown errors, missing evidence or an occupied path remain blocked. Recover actual faults with the stock Box controls; never resume a finished model.

If a known stock unload failure returns with the completed model's SD stream still active and unpaused, the finish sequence reports an explicit unload error and performs normal heater shutdown/exhaust, preserving the Box retry state and letting the stream reach EOF naturally. A paused, aborted or otherwise unverified stream remains an error; the macros never force print history to complete or resume it. The exact stock firmware response to a real mechanical failure is still hardware-dependent. A cutter command or returned status does not establish that the blade severed the filament. The optional cutter-tension extension remains disabled by default.

### Migration

- Remove installed `AMS MANAGED - NO CUT`, `AMS DIRECT - NO CUT`, `EXTERNAL SPOOL - NO CUT` and `AMS DIRECT - TPU` presets. Select the corresponding normal rigid-filament profile or the retained `EXTERNAL SPOOL - TPU` profile; change the actual feed path for TPU.
- Re-select the current printer and filament presets and re-slice saved projects, including the historical 3MF test projects in this repository. Their embedded old machine G-code may call `UNLOAD_FILAMENT` directly or lack the current clearance/source guards. Do not print those embedded legacy settings unchanged. A profile update alone does not replace embedded G-code.
- Install the matching `Fluidd/gcode_macro.cfg` and supported `printer.cfg` error-handler settings, preserving local calibration. Legacy G-code with `FINISH=KEEP` or no explicit finish policy safely retains the old no-auto-cut behavior; do not reinterpret old G-code as permission to cut unknown material. Legacy AMS=0 without explicit source is restricted to a clear Box path; use current profiles for direct feed.
- Cancellation, power-loss recovery with lost source, and error handling do not initiate automatic cutting. Actual hardware compatibility and cutting reliability require separate verification; use a manual recovery procedure if the stock cutter is unreliable.


## QiDi Box / AMS notes

* If a spool is unraveling in the QiDi Box AMS, check your rollers.
* QiDi Box essentially ruined one of my spools because a roller was not rolling smoothly.
* I resolved it by swapping rollers around. They pull out easily.

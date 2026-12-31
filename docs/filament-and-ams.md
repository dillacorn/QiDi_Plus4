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

## AMS tool-change clearance

The existing AMS MANAGED printer profile lowers the bed 2 mm before cutting during normal layer-by-layer printing. At layer Z below 5 mm it retains the original 5 mm lift, because the existing purge macro requires current absolute Z >= 5 mm. Sequential prints retain the original 5 mm lift and Z35 purge-area clearance. The end-of-print park and unload clearance are unchanged.

After cutting, unloading, reloading, purging and wiping, the toolhead clears the purge exit at Y305. Orca supplies the next print XY and absolute layer Z. No routine X/Y or Z homing is added during tool changes; startup and manual/recovery homing safeguards remain unchanged. The attempted mid-print XY rehome was removed after a test showed banding in the color-change region. Repeated sensorless homing may change the coordinate reference slightly; the precise cause of the banding has not been isolated. A prime tower can help stabilize extrusion following filament changes, but is not a correction for lost XY position.

No Fluidd changes or additional printer presets are required. Re-slice saved projects with the updated profile and observe the first color changes. The revised 2 mm lift and removal of rehoming still need physical print validation.

## End-of-print filament policy

| Profile | End of a successful print |
| --- | --- |
| `AMS MANAGED` | Cut and unload the verified final loaded Box slot, then shut down. |
| `AMS DIRECT` | Cut and unload a verified tracked Box slot; with no tracked slot, use cutter-only motion and manually withdraw the upstream filament. |
| `EXTERNAL SPOOL` | Cut only; never drive an AMS feeder. Manually withdraw upstream filament. |
| `EXTERNAL SPOOL - TPU` | Retain filament; no automatic cutter or unload. |

The normal profiles also skip automatic cutting for TPU or insufficient clearance. Never preheat the chamber with retained filament in the PTFE path. Automatic actions require the current print's recorded source, an active unpaused print, a ready hotend, verified park and travel limits, unshifted stock cutter geometry and the matching `_QIDI_FAIL_CLOSED` error handler. For a tracked Box slot, the final logical tool must map to the actual loaded slot; the stock `CUT_FILAMENT T=...` command receives that tool explicitly, as it does during routine tool changes. Legacy or direct-feed files without a final tool parameter may use a unique matching tool-to-slot mapping. An ambiguous mapping, sensor disagreement, busy Box, insufficient clearance or unresolved retry prevents automatic action. One guarded cut/unload retry is enabled by default with the compatible extension, for both tracked mid-print AMS tool changes and print completion. No motor current changes or forceful retraction are added.

A successful unload is verified using fresh Box state; a corroborated historical loaded-slot record is cleared. After stock manual recovery, startup can also clear the specific observed `QDE_004_009_<slot>` retry with a positive multiple of 1000 (observed 1000 and 2000) only if the saved slot states are all normal, the synchronized slot is empty and the last-loaded slot is empty or matches the retry slot, no tool change is pending, the Box is idle and both path sensors plus the Hall reading agree. The Hall reading can be inactive and is corroboration only. Unknown errors, missing evidence or an occupied path remain blocked. Recover actual faults with the stock Box controls; never resume a finished model.

If a known stock unload failure returns with the completed model's SD stream still active and unpaused, the finish sequence reports an explicit unload error and performs normal heater shutdown/exhaust, preserving the Box retry state and letting the stream reach EOF naturally. A paused, aborted or otherwise unverified stream remains an error; the macros never force print history to complete or resume it. The exact stock firmware response to a real mechanical failure is still hardware-dependent.

### Guarded cut / unload retry

**Cut / Unload Retry** is separate from **Double Cut**. The default-enabled
`PRINT_END.end_unload_retry` variable controls both a tracked AMS MANAGED
tool change and an AMS MANAGED/AMS DIRECT end-of-print unload. A compatible
cutter extra is required. There are no changes to Orca's tool-change or
finish G-code: the extension recognizes the existing explicit
`CUT_FILAMENT T=...` followed by the matching native unload mux handler.
The first native unload retains its stock shake and other recovery actions.

On the pinned one-Box/four-slot firmware, the exact native
`QDE_004_009_<slot>` failure stores the retry code and failed slot state
before calling the literal `PAUSE` script, and disables the feeder after that
call. The extension temporarily defers only that specific, corroborated
pause, waits for the native unload to return and the queued moves to finish,
and then rechecks context and sensors before requesting **one** additional
stock cut and, if still occupied, **one** additional native unload. At print
completion only, an owned recut may clear the extruder endstop and Hall path
while the Box hub remains occupied. If the same failed slot, exact retry
marker and counter are unchanged, the idle Box may perform that one native
unload to retract the remaining filament. This does not prove a successful
cut or unload; normal fresh-state verification still applies. Other pauses,
cancellations, exceptions, unknown faults, manual unloads, and unsupported
firmware are not intercepted. A normal successful unload adds no extra cutter
or feeder operation.

Starting the recut requires the same logical tool, loaded/failed slot, print and layer,
active unpaused SD stream, positive matching firmware retry counter,
idle Box, both path endstops and Hall evidence of filament, hotend extrusion
permission, unshifted XY coordinates, known homing/limits, and safe park and
Z clearance. A tool-change retry requires a recent matching original cut
in the current stock tool-change flow; it never rehomes or reduces the
already established Z clearance. A changed or cancelled stream fails closed.
If the stock recut or second unload returns a fully clear path with normal
slot states, the same-slot historical retry code can be reconciled only
after the owned recovery has observed the original occupied failure and
then corroborated the cleared path. No other retry code or slot is cleared.

- **Tool change:** a verified recovered unload allows the existing slicer
  sequence to load the next tool. A second known failure retains the stock
  pause, or requests it if the native handler did not; an unverified fault
  stops the stream rather than loading the next filament. No automatic
  resume or bypass of the stock recovery state is performed.
- **Print completion:** a retained same-slot unload failure returns to the finish
  macro without a third retry, even when the post-recut filament sensors do
  not authorize another unload. With verified homing, park, unshifted XY and
  model clearance, the macro withdraws from the rear push bar to X90 Y290
  at the existing Z, and shuts down heat while preserving the unresolved
  Box marker. A changed fault, unsafe position, cancellation or motion
  exception does not receive automatic retreat. Do not resume a completed
  model. Legacy compatible extensions retain the older guarded end-only
  retry when the new unload hook is absent.
- The independent Double Cut setting can still repeat a stock blade cycle
  within each cutter invocation. Cut-only external spool, TPU, and legacy
  KEEP flows remain unchanged.

Run `plus4-optional-tuning.sh` on the printer and select **5. Cut / Unload
Retry**, then **1. Install / enable tool-change and print-end retry**. The
installer upgrades recognized earlier macro regions and cutter sources,
preserves existing calibration and Double Cut settings, backs up changed
files, requires an idle printer with no queued jobs or heater activity,
and verifies the new Klipper process and unload-hook compatibility.
The standalone script includes the exact verified Python source, so no
separate source download is needed. Option 2 persistently disables both
retry contexts without removing the shared extra; option 3 is read-only
and reports compatibility and the last retry result. For a session-only
disable, use `SET_GCODE_VARIABLE MACRO=PRINT_END VARIABLE=end_unload_retry VALUE=0`.
No profile changes are required for the existing compatible slicer workflow.

The native failure notification may still appear even if recovery succeeds.
Initial validation must be supervised: offline sequence simulations test
native-call ordering, exact pause deferral, retry limits, cancellation,
unverified states, normal unloads and final retreat guards, but do not prove
that the physical cutter or an actual failed unload will recover. Do not
print if installation or compatibility verification fails. Recover actual
unresolved failures through stock Box controls.

### Migration

- Remove installed `AMS MANAGED - NO CUT`, `AMS DIRECT - NO CUT`, `EXTERNAL SPOOL - NO CUT` and `AMS DIRECT - TPU` presets. Select the corresponding normal rigid-filament profile or the retained `EXTERNAL SPOOL - TPU` profile; change the actual feed path for TPU.
- Re-select the current printer and filament presets and re-slice saved projects, including the historical 3MF test projects in this repository. Their embedded old machine G-code may call `UNLOAD_FILAMENT` directly or lack the current clearance/source guards. Do not print those embedded legacy settings unchanged. A profile update alone does not replace embedded G-code.
- Install the matching `Fluidd/gcode_macro.cfg` and supported `printer.cfg` error-handler settings, preserving local calibration. Legacy G-code with `FINISH=KEEP` or no explicit finish policy safely retains the old no-auto-cut behavior; do not reinterpret old G-code as permission to cut unknown material. Legacy AMS=0 without explicit source is restricted to a clear Box path; use current profiles for direct feed.
- Cancellation, power-loss recovery with lost source, and error handling do not initiate automatic cutting. Actual hardware compatibility and cutting reliability require separate verification; use a manual recovery procedure if the stock cutter is unreliable.


## QiDi Box / AMS notes

* If a spool is unraveling in the QiDi Box AMS, check your rollers.
* QiDi Box essentially ruined one of my spools because a roller was not rolling smoothly.
* I resolved it by swapping rollers around. They pull out easily.

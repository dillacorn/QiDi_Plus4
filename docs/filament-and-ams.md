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

As a safety guard, `PRINT_START` refuses an `EXTERNAL SPOOL` print when saved state indicates a loaded or synchronized slot, an unresolved slot/retry error, or a busy or occupied connected rear hub. Disabling Box management does not bypass this guard. `AMS MANAGED` requires an enabled, available Box with either a clean path or a single consistent synchronized loaded slot. Resolve ambiguous state with the stock Box controls before starting. `AMS DIRECT` intentionally allows manual routing through the Box without AMS startup management, but refuses a known active Box operation.

TPU-specific `AMS DIRECT - TPU` and `EXTERNAL SPOOL - TPU` variants keep the existing TPU printer-profile tuning while using the same source behavior described above.

## End-of-print filament policy

Use the normal profiles by default when chamber preheating is part of the workflow.

| Profile | End of a successful print |
| --- | --- |
| `AMS MANAGED` | Cut and unload the actual loaded Box slot, then shut down. |
| `AMS DIRECT` | Cut and unload a known valid loaded Box slot. With clean saved state and no tracked slot, use cutter-only motion, including when Box management is disabled; manually withdraw filament. A disabled Box with a stale loaded slot, another active slot, or pending recovery prevents automatic action. |
| `EXTERNAL SPOOL` | Cut only; never drive an AMS feeder. Manually withdraw upstream filament. |
| `AMS MANAGED - NO CUT` | Retain the final filament; ordinary in-print AMS tool changes still cut/unload. |
| `AMS DIRECT - NO CUT`, `EXTERNAL SPOOL - NO CUT` | Retain filament; no automatic end cutter or unload. |
| `AMS DIRECT - TPU`, `EXTERNAL SPOOL - TPU` | Always retain filament at the end; no cutter or unload. |

> [!WARNING]
> The NO CUT profiles are intended for prints that do not require chamber preheating. Filament left in a PTFE tube can soften or bind during a prolonged heat soak. Manually unload retained filament before heating the chamber, particularly when the retained material is heat-sensitive. Cutting alone does not clear the PTFE path on an external-spool or untracked direct-feed setup.

The default profiles also skip the end cutter if the final sliced filament is TPU. Automatic actions require a matching source recorded by the current `PRINT_START`, an active unpaused print, a ready hotend, compatible travel limits and stock cutter coordinates with essentially unshifted XY, and the matching `_QIDI_FAIL_CLOSED` virtual-SD error handler. Unknown or conflicting Box state, busy Box controls, a pending retry, missing required macros, or inadequate clearance (including room for stock unload-failure recovery) prevents automatic action. Inspect the console and manually unload before preheating when an action is skipped. For a tracked slot the stock hub input, loaded slot, runout input and Hall reading must agree before cutting; the state is rechecked before unloading and the clear hub plus fresh saved state must agree afterward. Actual cut or unload failures may still occur. A failed stock unload shuts off heating, retains the saved Box retry state, and reports an error; recover with the stock Box controls rather than resuming the finished print.

End-of-print cutting/unloading uses the stock Box workflow for a verified loaded slot. Cutter-only motion uses the stock Plus4 blade coordinates without requesting feeder movement. Neither path requires the experimental cutter-tension extension, a firmware update, or a changed unload speed. Startup full flush behavior after an unload is intentionally retained; additional purge waste is expected.

Install the matching `Fluidd/gcode_macro.cfg`, supported `printer.cfg` error-handler settings and Orca machine profiles together, preserving local calibration and unrelated settings. These checks are for stock Plus4 cutter placement and QIDI Box-capable firmware with the documented Box status interface; they do not detect every hardware modification, missing compiled command, or alternative firmware implementation. Use NO CUT and the appropriate manual procedure on unverified hardware/firmware. A firmware restart or power-loss recovery that loses the recorded source safely skips automatic end action. Previously sliced G-code without an explicit finish policy retains the old end behavior, while explicit source startup checks still apply. Re-select the updated machine preset and re-slice saved projects that contain embedded older G-code settings. Cancellation and error handling are not a normal print finish and do not automatically initiate a cut.


## QiDi Box / AMS notes

* If a spool is unraveling in the QiDi Box AMS, check your rollers.
* QiDi Box essentially ruined one of my spools because a roller was not rolling smoothly.
* I resolved it by swapping rollers around. They pull out easily.

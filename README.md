# QiDi Plus4

My Orca Slicer settings for the QiDi Plus4, with QiDi Box support and maintained Klipper `gcode_macro.cfg` / `printer.cfg` adjustments that can be changed in the Fluidd UI.

> [!IMPORTANT]
> **Choose the printer profile that matches the physical filament path.** Switching from high-temperature to lower-temperature filament without a proper unload can jam the hotend. An external-spool print must not start while the QiDi Box still reports a loaded/synchronized slot, an occupied rear hub, or unresolved recovery state. See [filament handling and AMS safety](docs/filament-and-ams.md).

## Find a guide

### Printing and calibration

- **[Filament handling & AMS profiles](docs/filament-and-ams.md)**: safe temperature swaps, QiDi Box behavior, `AMS MANAGED`, `AMS DIRECT`, and `EXTERNAL SPOOL`.
- **[Z-offset & bed leveling](docs/calibration.md)**: `get_zoffset`, QiDi leveling macros, and manual bed tramming.

### Performance and controls

- **[Double Cut and cutter controls](docs/cutter-tension.md)**: optional repeated stock blade cycle, install/uninstall/status in the tuning helper. Confirmed on one supervised unload; long-term reliability not established.
- **[Cut / Unload Retry](docs/filament-and-ams.md#guarded-cut--unload-retry)**: one additional stock cut/unload after the known, sensor-corroborated Box failure, during a tool change or at print end. Requires the compatible cutter extension; enabled by default with persistent installer controls. Physical retry recovery is not yet confirmed.

- **[Interfaces, performance & timelapse](docs/performance-and-interfaces.md)**: stock touchscreen, Fluidd, external KlipperScreen, optional host tuning, Obico, and timelapse settings.

### Upgrades and printed modifications

- **[Hardware, cooling & air quality](docs/hardware-and-air-quality.md)**: aluminum extruder tension bar, HEPA/charcoal filters, exhaust ducting, and cooling.
- **[QiDi Box modifications](docs/qidi-box-mods.md)**: filament guides, brackets, spool weight, and PTFE routing.
- **[Other printed modifications](docs/other-printed-mods.md)**: covers, door seals, camera brackets, and purge chute accessories.

### Additional guides

- **[External KlipperScreen client](docs/external-klipperscreen-client/README.md)**: control the printer from a separate laptop or touchscreen, without running the UI on the printer host.
- **[Corsi-Rosenthal Box](docs/CR_Box/README.md)**: supplemental room filtration, not a replacement for exhaust, HEPA/charcoal filtration, or ventilation.

## Orca Slicer printer profiles

**Optional bulk import:** [Download Qidi Plus4 - All Android Presets.zip](https://raw.githubusercontent.com/dillacorn/QiDi_Plus4/main/Orca_Slicer/Qidi%20Plus4%20-%20All%20Android%20Presets.zip)

The ZIP contains all four printer modes, ten filament presets, and six process presets. In OrcaSlicer (including Android ports), use **File → Import Configs**, not Open Project. If the ZIP is not accepted, extract it and import the individual JSON files, then select the desired printer, filament, and process.

This standalone export resolves inherited settings using the [OrcaSlicer v2.3.2 factory preset catalog](https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.3.2/resources/profiles) (catalog version 2.3.2.60). The [individual source profiles](Orca_Slicer/) remain authoritative; regenerate the optional ZIP whenever they change.

| Profile | Filament path and behavior |
| --- | --- |
| `AMS MANAGED` | Normal QiDi Box operation, with AMS startup, loading, unloading, and tool-change management. |
| `AMS DIRECT` | Filament runs through the QiDi Box, but the print uses `AMS=0` and skips AMS startup/tool-change management. |
| `EXTERNAL SPOOL` | Filament bypasses the QiDi Box; the profile uses `AMS=0 SOURCE=EXTERNAL`. |
| `EXTERNAL SPOOL - TPU` | External flexible filament, no automatic cutter or unload. |

Normal `AMS MANAGED` and `AMS DIRECT` profiles cut/unload a verified loaded Box slot at completion. `EXTERNAL SPOOL` cuts only; an untracked direct feed likewise cuts only. The optional `NO CUT` profiles and across-print startup-flush skipping are retired. Use `EXTERNAL SPOOL - TPU` for flexible filament: no automatic cutting or unloading. **Manually unload retained or cut-only filament before chamber preheating.** See [end-of-print filament policy](docs/filament-and-ams.md#end-of-print-filament-policy) for migration, guards and recovery.

**External-spool safety:** Unload the active filament using the QiDi Box unload procedure before feeding an external spool. Manually pulling filament from the toolhead does not reset Box synchronization. The `PRINT_START` external-spool guard also checks stale loaded-slot records, pending recovery and the connected rear hub, even with Box management disabled. `AMS DIRECT` intentionally permits manual routing through the Box, but inconsistent state prevents automatic end cutting or unloading.

## Optional host tuning

The [reversible Plus4 tuning script](plus4-optional-tuning.sh) provides optional controls for the stock QIDI screen stack, printer-host performance, Double Cut, and [Cut / Unload Retry](docs/filament-and-ams.md#guarded-cut--unload-retry). Select option 5 to install/upgrade and enable both retry contexts, disable persistently, or view status. The matching macros enable retry by default; Double Cut remains independent. These changes are **not required** to use the Orca profiles. See the [performance guide](docs/performance-and-interfaces.md) before applying them.

Calibration values and stability modifications documented here describe **my setup**, not universal defaults. Changing repository files does not automatically update live Fluidd/Klipper settings or installed Orca Slicer profiles.

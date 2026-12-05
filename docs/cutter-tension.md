# Experimental stock QIDI Box cutter tension extension

**Experimental; disabled by default. Physical testing has not demonstrated improved cutting reliability.** This optional host-side
Klipper extra does not flash an MCU or modify the stock compiled modules.
Existing OrcaSlicer AMS MANAGED G-code and the original CUT_FILAMENT command
remain unchanged. Only the verified one-Box/four-slot firmware build is
supported; a firmware change or unrecognized handler leaves the feature disabled.

The stock cutter attempts a -35 mm feeder move at 50 mm/s and 50 mm/s² and
then disables the feeder before engaging the blade. This extension preserves
that move, its dwell and synchronization, and the original blade coordinates.
It temporarily defers the matching disable operation and releases the feeder
after the cutter queue completes. No extra retraction or current increase is
added. Powered holding torque is not regulated tension and improved cut
reliability remains a hypothesis. Do not use unattended until validated.

## Physical test result

A supervised Plus4 unload with the extension enabled confirmed the runtime
hook (`held through cutter: slot2`) and logged the deferred feeder release.
The subsequent stock unload still failed with `QDE_004_009`. The extension
was disabled afterward. This establishes interception and release, not a
successful cut or improved reliability. The physical cause remains unresolved.

The concept resembles Happy Hare's upstream feeder tensioning, but this hook
retains QIDI's fixed pull and does not implement Happy Hare's independently
configured tensioning, fragment handling or cut verification. Either system
can still encounter mechanical cutting failures with the same cutter assembly.

## Install for review

Finish or cancel any active job first. Verify Klipper is idle, not paused,
and keep the bed clear. Back up the live printer.cfg (including your own
calibration); do not replace it with a repository copy. Retain both original
.so files. Copy Fluidd/klipper-extras/plus4_cutter_tension.py to the active
Klipper extras directory (typically /home/mks/klipper/klippy/extras).
Verify the exact firmware SHA-256 values against HASHES in the extra.
Do not install over an existing extra or duplicate config section.

Append this section to the active printer.cfg, before any SAVE_CONFIG
automatic calibration block:

```ini
[plus4_cutter_tension]
enable: false
```

Restart Klipper while idle. No MCU flash, other service changes, or slicer
updates are required. If Klipper fails to start, restore the live config backup
and restart Klipper. The extra file may remain unreferenced.

## Fluidd verification

First issue PLUS_CUTTER_TENSION with no parameters. Expect compatible=1,
enabled=0. If compatible=0, inspect the reason and stop; do not force-enable
or bypass hash checking.

To opt in for this Klipper session:

```gcode
PLUS_CUTTER_TENSION ENABLE=1
```

Use the existing normal QIDI Box unload or tool-change workflow on a clear,
idle, safely homed and heated printer with a known loaded slot. Supervise the
Box and cutter; stop if there is grinding, a stalled feeder, an incomplete
cut, a failed unload, or unexpected motion. Do not run a raw CUT_FILAMENT
against an unknown slot or leave a partially cut filament in the mechanism.
Query PLUS_CUTTER_TENSION again after the operation. A last value of
"held through cutter: slotN" confirms the software hook observed the
expected pull and waited before releasing; it does not prove physical tension
or a successful cut. "stock (no matching pull/disable)" means the override
did not take effect. Other stock/error results require investigation before
another test.

Disable immediately with PLUS_CUTTER_TENSION ENABLE=0. With enable: false,
a Klipper restart also returns to the stock behavior. Only set enable: true
after repeated successful supervised unloads and real AMS MANAGED tool
changes. To uninstall, remove the added config section while idle and restart
Klipper, then remove the extra if desired. Do not change any firmware hashes,
heater/motor limits or unrelated config to make it work.

## Offline validation

From the repository root:

```sh
PYTHONPATH=Fluidd/klipper-extras python3 -m unittest discover -s tests -p test_cutter_tension.py -v
```

The test doubles cover the ordering, stock fallback, release on error, and
shutdown on release failure. They do not execute the ARM binaries or measure
filament forces. Repeat the runtime compatibility probe and supervised Fluidd testing for
each installation. The initial physical test did not demonstrate a successful
unload; leave this feature disabled unless further supervised testing justifies
using it.

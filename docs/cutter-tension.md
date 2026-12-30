# Optional QIDI Box cutter controls

**Double Cut repeats the stock blade motion; long-term cutting reliability is not established.** Double Cut and feeder hold are off by default until explicitly selected. The separate Cut / Unload Retry uses the matching macro default when the compatible shared extension is installed. This optional host-side
Klipper extra does not flash an MCU or modify the stock compiled modules.
Existing OrcaSlicer AMS MANAGED G-code and the original CUT_FILAMENT command
remain unchanged. Only the verified one-Box/four-slot firmware build is
supported; a firmware change or unrecognized handler leaves the feature disabled.

The stock cutter attempts a -35 mm feeder move at 50 mm/s and 50 mm/s² and
then disables the feeder before engaging the blade. The feeder-hold option preserves
that move, its dwell and synchronization, and the original blade coordinates.
It temporarily defers the matching disable operation and releases the feeder
after the cutter queue completes. No extra retraction or current increase is
added. Powered holding torque is not regulated tension and improved cut
reliability remains a hypothesis. Do not use unattended until validated.

## Double Cut

The same extension can alternatively replace only the stock blade-motion block
inside the verified firmware's `CUT_FILAMENT` handler. It calls the stock
handler exactly once, leaving the feeder pull, extruder movements, positioning,
and unload/tool-change logic unchanged. The verified `box_extras.so` contains
the exact approach and blade strings at file offsets 0x787f8 and 0x78470;
its compiled handler loads those strings and calls
`gcode.run_script_from_command` (the original blade call is at 0x501d8 onward).
The override replaces the exact blade string only after observing the exact
stock approach (standalone or exact line-aligned suffix of a concatenated
positioning script) and checking homed axes, absolute unshifted XY position,
and travel limits. The verified firmware constructs the approach script by
concatenation. A rejected preflight reports the failed check in the status
reason and Klipper log. The script hook is restored on return or error.

| Cycle | First press | Partial release | Second press | Full release |
| --- | --- | --- | --- | --- |
| Stock cycle 1 | Y4.5 (500 ms) | Y8 | Y4.3 (500 ms) | Y20 |
| Stock cycle 2 | Y4.5 (500 ms) | Y8 | Y4.3 (500 ms) | Y20 |

The replacement is exactly two copies of the verified stock blade block.
Each complete cycle preserves the original faster first press, slower
second press, both 500 ms dwells, partial Y8 release, and final Y20 release.
It adds one complete stock blade-motion cycle without changing any
coordinates, feedrates, dwell values, motor current, feeder movement, or
calling `CUT_FILAMENT` a second time. This means four commanded engagements
with a full Y20 release between the two cycles; additional wear and reliable
mechanical release at Y20 require supervised validation.
Stock end-of-print blade-only macros that do not invoke
`CUT_FILAMENT` are not affected. The option is independent of the feeder-hold
option; only one may be enabled at a time to isolate the variables.
Unsupported firmware, a missing approach, changed blade string, or failed
preflight leaves stock motion unchanged and disables the blade option.

**Do not enable unattended.** A substituted block only confirms software
interception; it does not establish that the cutter fully releases, that
the filament was severed, or that its mechanical reliability improved.
The modified stroke needs supervised hardware validation with the user's
actual cutter geometry.

## Physical test results

On December 18, 2026, a supervised unload with Double Cut enabled reported
`compatible=1 enabled=1 last=blade block substituted (cut not verified)`
and the owner observed the altered cutting movement. This verifies live
interception and observed motion in that test, not repeated reliability,
cut force, or mechanical wear.

### Feeder hold (previous test)

A supervised Plus4 unload with the extension enabled confirmed the runtime
hook (`held through cutter: slot2`) and logged the deferred feeder release.
The subsequent stock unload still failed with `QDE_004_009`. The extension
was disabled afterward. This establishes interception and release, not a
successful cut or improved reliability. The physical cause remains unresolved.

The concept resembles Happy Hare's upstream feeder tensioning, but this hook
retains QIDI's fixed pull and does not implement Happy Hare's independently
configured tensioning, fragment handling or cut verification. Either system
can still encounter mechanical cutting failures with the same cutter assembly.

## Install, uninstall, or view status

Run the existing `plus4-optional-tuning.sh` on the printer and select
**Double Cut**. Install verifies the matching firmware and extension source,
backs up the live files, sets `repeat_blade: true` and `enable: false`,
restarts the Klipper service (not merely the configuration), and verifies
runtime activation. It refuses printing, heating, paused or queued jobs,
and unresolved AMS recovery. Disable/uninstall disables the repeated blade cycle while retaining the shared extension if Cut / Unload Retry is enabled. Otherwise it removes only the recognized cutter extension and its known configuration section, then verifies stock behavior is restored. Both actions preserve printer calibration and other settings.
Status is read-only; neither routine initiates filament motion or heating.
An existing feeder-hold configuration must be disabled separately first.
The standalone helper embeds the matching source and checks its SHA-256 before installing; a repository checkout uses its adjacent source. The separate Cut / Unload Retry menu upgrades the shared extension, without changing Double Cut settings. No Fluidd enable/disable commands are required for normal use.

## Manual installation (review/testing only)

Finish or cancel any active job first. Verify Klipper is idle, not paused,
and keep the bed clear. Back up the live printer.cfg (including your own
calibration); do not replace it with a repository copy. Retain both original
.so files. Copy Fluidd/klipper-extras/plus4_cutter_tension.py to the active
Klipper extras directory (typically /home/mks/klipper/klippy/extras).
Verify the exact firmware SHA-256 values against HASHES in the extra.
For a new installation, do not overwrite an unrelated extra or duplicate a
config section. For an upgrade of this exact extension, back up the installed
Python file and config, verify the installed file is a previous revision of
this extension, then replace only that Python file. Preserve existing
calibration and configuration; the new `repeat_blade` option defaults to false.

For a new installation, append this section to the active printer.cfg before
any SAVE_CONFIG automatic calibration block. For an existing installation,
reuse the existing section and keep both options disabled for manual testing:

```ini
[plus4_cutter_tension]
enable: false
repeat_blade: false
```

Restart Klipper while idle. No MCU flash, other service changes, or slicer
updates are required. If Klipper fails to start, restore the live config backup
and restart Klipper. The extra file may remain unreferenced.

## Fluidd verification — repeated blade stroke

With the installed updated extension and Klipper idle, query
`PLUS_CUTTER_STROKE` without parameters. Expect `compatible=1 enabled=0`.
Keep `PLUS_CUTTER_TENSION` disabled. If compatibility is 0, stop; do not
bypass the checks. To opt in for this session:

```gcode
PLUS_CUTTER_STROKE ENABLE=1
```

Only run a supervised normal QIDI Box unload/tool-change with a known loaded
slot, clear bed, safely homed printer, and appropriate hotend temperature.
Observe both complete stock cycles and the Y20 release between them; stop on grinding,
missed steps, binding, or incomplete cutting. Check the normal unload result
and query `PLUS_CUTTER_STROKE` again: `blade block substituted (cut not verified)`
means the exact script was replaced, not that the cut succeeded. Other stock
or error results do not establish interception. Do not retry a failed
partially cut filament blindly.

Disable with `PLUS_CUTTER_STROKE ENABLE=0`. With `repeat_blade: false` a restart
also restores stock blade behavior. Do not set it true at startup until
repeated supervised cuts and real AMS MANAGED tool changes succeed.

## Fluidd verification — feeder hold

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

The test doubles cover the ordering, stock fallback, release on error,
shutdown on release failure, exact blade script replacement, one stock feeder
pull, geometry checks, mutual exclusion, and no retry after script failure.
They do not execute the ARM binaries or measure filament forces. Repeat the runtime compatibility probe and supervised Fluidd testing for
each installation. The initial physical test did not demonstrate a successful
unload; leave this feature disabled unless further supervised testing justifies
using it.

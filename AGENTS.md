# Repository instructions for QiDi Plus4

Applies to the printer configuration, documentation, scripts, test G-code, and Orca Slicer profiles in this repository.

## Printer and configuration safety

- The repository holds QiDi Plus4-specific Orca Slicer profiles, QiDi Box/AMS workflows, Fluidd/Klipper printer and macro adjustments, sample print files, and optional host tuning. These are repository files, **not proof of the currently running printer firmware or live configuration**.
- Inspect the applicable files and current printer/firmware state before proposing machine-specific commands. Preserve user-tuned offsets, bed calibration, hardware assumptions, temperature/current limits, and installed configuration. Do not copy a documented calibration value to another machine as if it were universally correct.
- Preserve the distinct `AMS MANAGED`, `AMS DIRECT`, and `EXTERNAL SPOOL` filament flows. Never bypass the documented external-spool/QiDi Box synchronized-slot guard or assume pulling filament from the extruder has reset the Box state.
- Changes to heaters, motors, G-code safety checks, startup/shutdown macros, filament loading/unloading, or Z-offset can affect physical hardware. Clearly separate source edits, offline validation, printer configuration deployment, and executing live motions/heating. Confirm safety and obtain explicit approval for live or potentially damaging actions.
- `plus4-optional-tuning.sh` must retain reversible user-chosen changes. Do not disable the stock screen stack, Obico, webcam functions, Klipper/Moonraker, or unrelated host services merely to optimize performance; keep Obico available and prefer tuning/capping optional load where needed.
- Never publish secrets, Moonraker API tokens, Wi-Fi credentials, private device addresses, or complete private printer configuration dumps.

## Merge and release authorization

Operate autonomously within the user's approved scope. Do not add unnecessary repeat-approval checkpoints.

- Investigating, implementing, fixing, testing, committing scoped work to a feature branch, or preparing an ordinary review PR does **not** by itself authorize merging to the default branch, creating a tag, publishing a GitHub Release, distributing a build, or deploying to devices.
- An explicit instruction to merge, apply directly to `main`, tag, or release authorizes that named operation for the specified work. An approved release includes the necessary scoped merge unless the user specifies another target or restriction. Do not demand another approval for already-authorized steps.
- Authorization for an **unfinished** merge or release survives related small fixes, revisions, and testing pauses. If the user interrupts an approved release to correct something, "good to go", "working, continue", or a similarly clear signal may resume that same pending release without asking for the original approval again.
- Respect "wait", "hold off", and cancellations. A pause stops delivery until the user clearly resumes; cancellation withdraws approval. Materially different work, a changed release target, or an altered version beyond what was authorized requires renewed authorization.
- Approval is **single-use**: after the authorized merge/release finishes, it does not authorize another merge or release, including a follow-up patch. Positive feedback alone ("perfect", "that works") cannot start a new delivery operation when none is pending.
- The user may approve a merge or release without personally testing it. Run the available relevant static/automated checks, report meaningful failures, and distinguish automated validation from unperformed real-device/runtime tests. Do not impose user testing as an extra requirement if the user explicitly elects to proceed.
- Drafting release notes, suggesting a version, or preparing a branch/PR is not publication. Publishing workflows, temporary GitHub Actions release bridges, Git tags, Releases, uploads, and external release artifacts require the active authorization for that exact publication.
- Never equate approval for a GitHub Release with approval for unrelated distribution, production deployment, hardware changes, destructive data operations, credential exposure, or external-provider settings.

## Validation and delivery

- Validate Bash scripts with `bash -n` (and ShellCheck if available), review G-code/Klipper macro syntax and the matching printer/firmware semantics, and check that slicer profile references agree with documented source modes.
- Offline checks cannot establish that a print, tool change, purge, or physical calibration is safe on a live Plus4. State required controlled hardware tests honestly.
- A GitHub commit or release does not update the printer's Fluidd files, slicer configuration, or firmware. Treat actual deployment as separate from publication.

### End-of-print filament regression checks (development only)

- Exercise explicit source and finish-policy combinations with Box disabled, absent, busy, valid loaded slots, inconsistent saved state, pending recovery, and sensor disagreement. Cover all supported slot indices, external-spool TPU and retired NO CUT/legacy KEEP compatibility, missing prerequisites, coordinate limits, stale or lost source, and fresh post-cut/post-unload state. Verify error shutdown and that a refused/failed unload is never reported as confirmed. Keep fixtures offline; do not add runtime dependencies or require a separate physical print for every combination. Actual hardware compatibility and mechanical reliability remain distinct from template tests. The supported rigid profiles always request their guarded finish action; do not reintroduce across-print retention or skip the full managed startup flush based on historical state. Never convert legacy KEEP into an automatic cut. Run `PYTHONPATH=Fluidd/klipper-extras python3 -m unittest discover -s tests -v` (Jinja2 is a development-only test dependency).

### Startup purge regression checks (development only)

- Run these checks whenever modifying Orca printer/filament profiles, startup purge or wipe G-code, or related tool-change/startup macros, before merging or publishing the changes to either repository. Use temporary offline scripts or existing development tools as needed; do not ship a user-facing validator, require Python/post-processing in Orca, or add a runtime dependency for this purpose.
- Keep the adaptive bed purge and endpoint wipe exclusively in machine start G-code. Keep shipped filament start G-code empty. Never use `filament_extruder_id == initial_tool` as a startup-only guard: it becomes true again when switching back to the initial tool.
- Parse every shipped printer preset and all shipped filament presets. Check each of the four adaptive purge branches and the no-clear-edge case, preserving source selection, TPU handling, reserved bed strips, configured excluded areas, extrusion modes/balance, and intended Z state. Verify the complete wipe sequence and its closed orbits.
- Inspect representative newly sliced single- and multi-material plain G-code when available, including the initial tool selection and later changes away from and back to the initial tool. Require exactly one ordered startup purge marker pair before the first model layer, at most one adaptive bed purge within that pair (none when no edge qualifies), and no duplicate startup or mid-print adaptive purge. Check for the historical Z0.28 F1200 followed by an XY purge start at (55,3), (3,25), (55,302), or (302,25), or the equivalent movement sequence if coordinates or feedrates change. Inspect post-tool-change XY/Z ordering and clearance before travel over printed material.
- Inspect embedded 3MF filament overrides and exported filament-start metadata when validating saved projects; updating installed presets alone does not replace project-specific settings. Reject stale adaptive purge commands, including those hidden by project-specific preset names. Preserve unrelated project settings and ordinary AMS flushing. If actual sliced output is unavailable, report that limitation and do not represent static checks as generated-G-code or hardware validation.
- Regression-test the known failure (returning to the initial tool re-runs the obsolete bed purge at printing height) and corrected behavior with offline fixtures or actual supplied G-code. Reject a detected unsafe sequence before publishing affected changes. Keep private print files and temporary validation tooling out of shipped profiles and user documentation.

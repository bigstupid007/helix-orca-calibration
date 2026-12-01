# Phase 3 live Temperature qualification

The Founder said “Phase 3 is authorized” on November 30, 2026 in the
[architecture review](https://chatgpt.com/c/6b0cb208-0370-83e8-9fc7-6c81483588f3).
[Issue #18](https://github.com/bigstupid007/helix-orca-calibration/issues/18)
owns one owner-started Voron 2.4 print. The candidate starts from the
[completed Phase 2 proof](HELIX_ORCA_PHASE2.md) at
`8e1f4553989954046e5109fc5f29d2a97cfb27e6`.

## Implementation

The installed Voron target uses HelixScreen `v1.1.0-beta.12` at
`00a9fe6030c37d56748b2122b41fd36de1fdf831`. Its plugin Start and file-transfer
APIs use a broad Moonraker write grant. The Phase 3 plugin uses the existing
`storage` grant, Moonraker Agent events and the already exposed single
`orcacal` storage file. The native file metadata check uses a permissionless
Helix method. The exact stock Print screen is the owner's Start surface.
[Pinned Helix plugin API](https://github.com/prestonbrown/helixscreen/blob/00a9fe6030c37d56748b2122b41fd36de1fdf831/docs/devel/PLUGIN_DEVELOPMENT.md)

The Windows Script capability derives from the tested Phase 2 plugin. It
uses the same native generation, slice, export and preset transaction APIs
through the isolated `2aeb1488` build with Tools granted. It requires the
named disposable Voron machine, process and filament presets and the
approved material-specific range. It restores the temporary calibration
settings and reopens the disposable origin before publishing a local receipt.
A verified return can change only the original slot's normal nozzle
temperature for the active extrusion variant. Its other variants, saved
settings and the original first-layer setting are checked
after the edit. The preset edit remains unsaved. The journal consumes the
return and distinguishes a historical acknowledgment from a live unsaved edit.
If the best band is the original nozzle temperature, it records the owner's
choice as already set without creating an unrelated edit.

## Physical Start gate

The one-shot helper stages a new hash-named G-code file with Moonraker
`print=false` only after exact-file preflight. It verifies the idle target,
empty queue, unchanged reviewed printer configuration and active spool. It
reads back the upload, checks the bytes and binds the new file UUID to the
Helix receipt. The owner uses the stock **Print** button for the exact file
once the independently verified Ready state appears. The stock pre-print
options and single-tool path must retain the original file for this run.
[Moonraker file API](https://moonraker.readthedocs.io/en/latest/external_api/file_manager/)

Moonraker job history assigns a new UID when it observes the print start.
History alone can miss an intermediate status transition. The observer also
requires gap-free evidence from the existing G-code response buffer and
Klipper's bounded read-only log. It checks one exact file open and selection,
one execution beginning at byte zero, one end-of-file receipt and the exact
terminal byte position. The proof requires the same Moonraker history UID,
metadata UUID, filename, upload SHA-256 and positive completed duration.
An interrupted log window, an additional execution, a replacement file or
a printer-side pause and resume closes this controlled proof safely.
[Moonraker job history API](https://moonraker.readthedocs.io/en/latest/external_api/history/)

## Read-only target observations

The actual Voron was ready and idle, with heater targets at zero and an empty
queue. Moonraker `d5ee171` exposes the history and G-code response APIs.
Three recent completed rows had exact filename and byte-count open receipts
in the retained response buffer. The current Klipper log served bounded HTTP
byte ranges. Archived slices of the latest completed job contained one
fresh SD-card entry and an EOF and exit at its recorded byte count. The
actual configuration identified CoreXY, the stock start
and end macros and no registered Helix skip wrapper commands.

Spoolman identified the active spool as ELEGOO ASA, with recorded reference
settings of 265°C nozzle and 95°C bed. The final calibration range requires
the matching selected disposable Orca profile and the physical spool check.
The accepted Phase 2 PLA range remains historical evidence.

The source-matched beta.12 developer binary opened the native chooser and
Temperature overlay in an isolated network-disabled container. The
preparation and result controls stayed hidden without a qualified receipt.
This verifies the closed state on the deployed Helix source version. The
actual stock Print dispatch and final Voron G-code still require preflight.

## Access and recovery

The exact Windows launch entry point is in the
[Spare access runbook](SPARE_TEST_ACCESS.md#verified-spare-launch).
The target's 17 currently installed plugin files and original storage were
captured privately before any installation and the files were SHA-256
verified. Phase 3 uses a dedicated storage key. A reversible installation
must preserve the prior plugin package and the canonical values of its two
existing storage keys. The previous package and those values must be checked
after rollback. A completed run must also verify the normal Windows Orca
profile fingerprint and retain the disposable artifact and result receipts.

## Current status

Spare access remains required to qualify the actual copied presets and
prepare the exact native artifact. The Voron is still on the original
package. The physical test has not started. [Issue #18](https://github.com/bigstupid007/helix-orca-calibration/issues/18)
records the current checkpoint and exact evidence boundary.

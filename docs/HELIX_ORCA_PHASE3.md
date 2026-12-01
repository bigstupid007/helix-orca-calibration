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

Spoolman and Helix both identified the external spool as ELEGOO ASA.
The recorded material settings include 265°C nozzle and 95°C bed. The
read-only Voron configuration has a stored 100°C bed mesh and room for the
native tower's motion bounds.

## Native offline qualification

The source-matched beta.12 developer binary opened the native chooser and
Temperature overlay at 11 viewports in a network-disabled container. The
preparation and result controls stayed hidden without a qualified receipt.
GPT-6.2 Astra cleared the reviewed candidate
`7636db8fbcaca91cc175fe0b4921754b09969805`. All 34 focused Phase 3 checks
passed independently. The full suite passed 310 tests.

The isolated Windows nightly at
`2aeb1488bdeb945a970c207009a85175e2d02718` ran on Spare with its own Orca
and WebView2 data trees and the script's Tools permission. The actual
Voron printer and process settings came from the native embedded profiles
of a completed ASA job, checked against the copied source presets. The
filament came from the byte-matched saved ASA preset. The nightly expanded
one Marlin-specific machine limit from `0.01` to `0.01,0.01` on project
load. The first rehearsal correctly held its export on this difference.
Orca's official preset save API carried the expanded representation into
the backed-up disposable Klipper machine copy. The effective normal-mode
value stayed at 0.01 mm. The full preset and slot snapshots matched across
the subsequent native reopens.

The 270/265/260°C tower covered 150 layers in three bands of 10 mm. A
simulated 265°C choice modified the normal nozzle target for Direct Drive
Standard in slot 1 and stayed unsaved. All saved settings, the five
inactive variant entries and the first-layer nozzle values matched the
baseline. An identical delivery and a conflicting replay retained the
original acknowledgment. The 1,435 normal Orca profile files had the same
aggregate SHA-256 before and after the Windows work.
[Native evidence](evidence/issue-18/offline.json) ·
[Unsaved rehearsal result](evidence/issue-18/spare-265-unsaved.png)

The original High Temp Plate copy generated a 110°C bed target, consistent
with the previous ASA print. ELEGOO recommends a bed range of 90–100°C.
A separate disposable copy uses 100°C for the bed and first layer.
The original copied filament and its saved project were retained. Both
native exports used the same 270/265/260°C nozzle commands and motion.
The only executable differences were the two bed temperature arguments.
Stock Print in a network-disabled, single-spool ASA fixture dispatched the
exact 100°C hash-named file and reached completion. The offline rehearsal
ID and file are for qualification. The live procedure requires a fresh
owner Prepare action and a fresh exact-file preflight.
[Stock mock completion](evidence/issue-18/stock-100-mock-complete.png) ·
[ELEGOO ASA specifications](https://www.elegoo.com/products/asa-filament-1-75mm-colored-1kg)

## Access and recovery

The exact Windows launch entry point is in the
[Spare access runbook](SPARE_TEST_ACCESS.md#verified-spare-launch).
The target's 17 installed plugin files and original storage were captured
privately and checked against readback. The saved baseline includes
`v1_parameter_drafts` and `v1_session`. Phase 3 uses a dedicated storage key
and the existing `storage` grant.

Stage the reviewed package in the existing Moonraker config qualification
folder outside the watched plugin tree. Verify the six candidate file
hashes and the retained original before swapping. Keep the exact original
directory under that qualification folder while the new package occupies
`helixscreen/plugins/orcacal`. Helix beta.12 resynchronizes that path on
Moonraker file-list notifications. For rollback, park the Phase 3 directory
under the qualification folder, move the retained original to the watched
path and compare all 17 file hashes and both previous storage values. After
an interrupted move, locate both directories and verify their hashes before
another move. Any G-code retained as proof belongs to the specific run that
produced it. [Pinned Helix plugin sync](https://github.com/prestonbrown/helixscreen/blob/00a9fe6030c37d56748b2122b41fd36de1fdf831/src/plugin/plugin_source_app.cpp)

## Current status

The 100°C fixture passed the offline native rehearsal. The Voron was idle
with its original package and empty Phase 3 file and storage checks at the
checkpoint. The physical qualification awaits the owner's confirmation of
the installed build plate and then the owner-started test. Live installation,
exact-file publication and physical completion remain open.
[Issue #18 checkpoint](https://github.com/bigstupid007/helix-orca-calibration/issues/18#issuecomment-7301730892)

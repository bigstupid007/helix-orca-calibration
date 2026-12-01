# Phase 2 offline Temperature round trip

[Issue #17](https://github.com/bigstupid007/helix-orca-calibration/issues/17)
records the November 30, 2026 Founder authorization. This experiment starts at
the [Phase 1 proof](ORCA_PHASE1_PROOF.md), commit
`6c1fa3c158c243991c859254fd385095b63fc2b4`.

## Candidate

- The namespaced native Helix plugin extends the accepted Home tile, chooser
  and Temperature overlay. It uses Preston’s native Start and result dialog
  from the [current calibration bridge example](https://github.com/prestonbrown/helixscreen/tree/ee06ea46df4150793cbc0530579bfede931949ae/examples/plugins/calibration-bridge).
- `orca_phase2_temperature.py` is a self-contained local Orca Script plugin.
  It reuses Phase 1’s `calibration_generate_test`, `plate_slice`,
  `project_export` and slot-bound `begin_update` APIs. Its one declared
  permission is Tools. The dock processes requests while it is open. The
  proof is scoped to the exact signed-out Windows nightly and the separate
  Phase 2 data directory.
- Helix grants are `storage` and `moonraker_write`. The proof transports the
  latest durable job state through authenticated copies over the existing
  owner-launched Spare SSH connection. The Helix side reads a mounted receipt
  through the [1.1.1 stock mock configuration file API](https://github.com/prestonbrown/helixscreen/blob/334379da65d5eb60e446c4f77110ba98bdbe197d/src/api/moonraker_api_mock.cpp).
  The mirror verifies the export SHA-256 and size and stages it under a
  unique immutable filename. It has no print or preset API. A Helix native
  Start tap is required before the plugin calls the stock mock.

## Invariants

- The request binds the offline session, job number and Temperature range.
  Ready and chosen also bind the exact file, digest and byte count. The native
  print must transition to printing after Start and then report completion
  for the same filename and positive duration. The Start intent must reach
  native storage before the call. A disconnected printer or a screen restart
  during printing interrupts the job. The stock mock exposes filename and
  elapsed progress with no per-invocation ID. An out-of-band re-Start of the
  same file before elapsed progress advances is indistinguishable. The proof
  uses one controlled mock and one supported Start entry point.
- Orca retains the original saved and edited settings separately from the
  prepared working copy. It checks the exact native change receipt, restores
  those temporary keys, and reopens the original disposable project before
  publishing Ready. The experiment requires a clean saved fixture and refuses
  a dirty origin. Restoration uses target-bound transactions. Its guards
  cover the tracked preset settings, slot assignments and owned disposable
  generated project.
- On return, Orca rechecks the original project path, disposable preset in
  slot 1 and saved and edited settings. It never supplies a preset name to
  `begin_update`, which could reassign the slot. Only the normal nozzle
  temperature is staged. The native result must report dirty and the saved
  values and first-layer temperature must still match the original snapshot.
- A restart can recover a prepared job or a pending result from native storage
  and the Orca journal. A terminal apply consumes that job. If a restart
  leaves the fate of the native commit uncertain, the experiment requires a
  fresh job. A historical delivery is separate from the present unsaved edit.

## Exact targets

| Component | Identified target |
| --- | --- |
| HelixScreen | `v1.1.1`, source `334379da65d5eb60e446c4f77110ba98bdbe197d`, official Ubuntu 22.04 developer artifact `15151731848` from [Build 45877726266](https://github.com/prestonbrown/helixscreen/actions/runs/45877726266). ZIP SHA-256 `55579902f7e84678d5614b097389cf72ef702a90e1a5f068461819254aabd703`. Binary SHA-256 `f8189ea6a0645aa0339ac894b2e8f0692cedb83b26dbb34459fb0318b37b9458`. |
| Helix assets | Official [1.1.1 desktop release](https://github.com/prestonbrown/helixscreen/releases/tag/v1.1.1), ZIP SHA-256 `bc90c82ebff5ed2806489fb1656242710021621a37d0fe5b87a7d412a8e4bc44`. The distribution binary omits the test and native remote-control build features used in the proof. |
| Orca on Spare | The exact Windows portable Phase 1 nightly at `2aeb1488bdeb945a970c207009a85175e2d02718`. Phase 2 uses its own `--datadir` and child-only WebView2 folder. See the [Phase 1 binary receipts](evidence/issue-16/windows.json). |

The developer runtime launches with `--test`, Docker `--network none`, a
read-only root, read-only plugin and G-code mounts, a private native control
socket and a dedicated configuration directory. The test access to Spare is
the existing [owner-launched worker](SPARE_TEST_ACCESS.md).

## Run the paired proof

On devbox, retain the verified Helix ZIP and binary in
`~/.cache/helix-orca-calibration/phase2/release` and `developer` respectively.
The cache contains the official release asset tree and the verified CI binary.
After CI artifact expiry, upstream’s normal developer build at the same source
commit with its recorded recursive submodules is the source fallback. A rebuilt
binary requires its own recorded SHA-256 and runtime qualification.

1. Run `python3 scripts/phase2-offline.py start` in this worktree. The helper
   uses a new test settings tree and stock simulation with no external network.
2. With the Spare worker present, capture `python3 scripts/phase2-offline.py
   fingerprint`, then run `stage`, `launch` and `inspect` using the same helper.
   `stage` copies the historical disposable fixture into this run’s Windows
   data tree and stages the local Orca package. Install the staged `.py`
   through Orca’s normal local plugin installer and explicitly grant Tools.
   Open the **Temperature Round Trip (offline)** capability on the isolated
   `origin.3mf`. `inspect` records the isolated Orca and WebView2 processes.
3. Run `python3 scripts/phase2-offline.py mirror --seconds 180` while testing.
   Open **Orca Calibration → Temperature** in Helix. Prepare the 225–215°C
   tower. Inspect its matching receipt before tapping **Start mock print**.
   After the native mock completes, choose 220°C in **Pick result**.
4. Capture the original Orca filament visibly modified and unsaved. Verify
   the first-layer value, saved values, active selection change, reassigned
   slot refusal, duplicates, interrupted delivery and process restart.
   Check the normal configuration fingerprint again after closing the test
   Orca session and discarding the isolated edit.
5. Stop the Phase 2 mock with `python3 scripts/phase2-offline.py stop`.
   Discard fixture edits in the isolated Orca UI and stop the temporary Spare
   worker with `python3 scripts/spare-access.py stop` after collecting proof.

## Evidence status

The native Helix run used a verified Phase 1 export and fixture
acknowledgements. It verified idle Prepare, the matching stock mock Start and
completion, the native 220°C return, wrong-job rejection and restart before
Start and after selection. A second native run restarted during printing and
required a fresh job. The Python checks use a host-contract fake.

Spare’s temporary access worker was disconnected during these runs. The paired
Windows runtime, native preset edit and normal-profile fingerprint comparison
remain pending in [Issue #17](https://github.com/bigstupid007/helix-orca-calibration/issues/17).

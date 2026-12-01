# Orca Phase 1 Temperature proof

[Issue #16](https://github.com/bigstupid007/helix-orca-calibration/issues/16)
records the Founder’s November 30, 2026 authorization. The experimental branch
starts at main revision `523bc5d21a83bb4fe555a17922ed1b28eeba8122`.
[Issue #14](https://github.com/bigstupid007/helix-orca-calibration/issues/14)
and [draft PR #15](https://github.com/bigstupid007/helix-orca-calibration/pull/15)
are historical records.

## Windows result

**Passed on Spare on November 30, 2026 (America/Chicago).** The stock UI and
the reviewed plugin each exported a native three-band tower using the Creality
Ender-3 V2 0.4 mm nozzle and 0.20 mm Standard process. The Windows
G-code identifies OrcaSlicer 2.6.0-dev. The raw files differ only in the
generation timestamp comment on line 2. All 30,743 executable commands,
150 layer heights through 30 mm, and the three extrusion bands matched.

| Check | Observed Windows result |
| --- | --- |
| Active selection switched from A to B | Apply returned to A in slot 1 and Orca's Material settings showed its unsaved asterisk and 220°C for other layers. A's first layer stayed 214°C. B stayed 205°C. |
| Origin slot reassigned from A to B | Apply refused. Captures before and after the click show the same mappings, B at 205°C in both slots, unchanged saved values, the same active preset status and the same model ID. |
| A assigned to both slots | Apply reported slots 1 and 2, and both slot readbacks showed the same unsaved 220°C edit. This case retained the temporary 225°C first-layer value set during native generation. |
| Host permission | Declining Tools left activation disabled with zero capabilities. Consent enabled the one Script capability and only the explicit Tools grant. |
| Preservation | The saved A and B test preset files matched their initial hashes. All 1,435 normal Orca settings and profile files matched their before and after aggregate hash. |

The installed Python file matched the tested source at `dc4eba13` by SHA-256.
Test edits were discarded after capturing the unsaved state. The isolated Orca
and WebView2 processes exited, and the temporary test worker was stopped.
[Structured Windows evidence](evidence/issue-16/windows.json).

## Target

| Item | Identity |
| --- | --- |
| Validation target | Spare, Windows x64, signed-out isolated portable Orca |
| OrcaSlicer source | [2aeb1488bdeb945a970c207009a85175e2d02718](https://github.com/OrcaSlicer/OrcaSlicer/commit/2aeb1488bdeb945a970c207009a85175e2d02718) |
| Official portable archive | GitHub nightly asset ID `814778994`, published November 30, 2026 |
| ZIP SHA-256 | `45c2d41323db6cd9d6db5854276c7057aef345666209ea70a4d1dd14d2df2db7` |
| `orca-slicer.exe` SHA-256 | `8cc6cad137577224f4728b27a054773bc4b573c45099ab9b2dccb30d9ac2b809` |
| `OrcaSlicer.dll` SHA-256 | `cd6aa51f338d05bac4f556c9cd91455703512fb2b5f5e319755bbbce0e9660cf` |
| Datadir | `%LOCALAPPDATA%\HelixOrcaCalibration\phase1-2aeb1488\data` |
| WebView2 | Child-only `WEBVIEW2_USER_DATA_FOLDER` under the isolated datadir |

GitHub’s nightly tag moves. Resolve the release asset by ID and verify the ZIP
before extracting or staging. The source revision and all three digests were
verified on devbox. [Official nightly release](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/nightly-builds).

## Source findings

- **Generate, Slice & Export** calls `calibration_generate_test`, `plate_slice`
  and `project_export` through in-process `orca.host.tools.call`. The calibration
  command uses the same `Plater::calib_temp` operation as the native Calibration
  dialog. The plugin checks the reported parameters, slot, preset, model,
  completed slice and local export before enabling the second action. The
  generation receipt includes the project and object names and their counts.
  Orca exposes the model ID in a separate object listing, so the plugin first
  compares the receipt and live project, then retains the ID for later checks.
  [Native command source](https://github.com/OrcaSlicer/OrcaSlicer/blob/2aeb1488bdeb945a970c207009a85175e2d02718/src/slic3r/GUI/Mcp/Tools/PlateTools.cpp).
- **Apply to Originating Preset** uses the native filament transaction. It
  binds the original 1-based slot without passing a replacement preset name.
  It verifies the name and slot returned by `begin_update`. Orca rechecks the
  edited target and mapping at commit. The update stages only the normal
  `nozzle_temperature` setting as `220`. Orca owns the unsaved indicator.
  [Transaction source](https://github.com/OrcaSlicer/OrcaSlicer/blob/2aeb1488bdeb945a970c207009a85175e2d02718/src/slic3r/plugin/host/PluginHostPresets.cpp).
- A filament preset is shared by every slot assigned to it. The tool reports
  all affected slots using Orca’s commit response. The proof observes the
  current mapping at apply time and is scoped to one open panel and one
  generated model. The native API exposes no assignment history through this
  path. [Preset API design](https://github.com/OrcaSlicer/OrcaSlicer/blob/2aeb1488bdeb945a970c207009a85175e2d02718/docs/HLSD/preset-plugin-api.md).
- The package requests **OrcaSlicer Tools**. This stock permission grants
  broad access to Orca’s native command surface. The proof uses it from the
  host-owned Script worker and restricts its actions to the isolated test
  configuration and the two named disposable user presets. It exports only
  to host-provided plugin storage and checks the process preset for external
  post-processing. [Permission design](https://github.com/OrcaSlicer/OrcaSlicer/blob/2aeb1488bdeb945a970c207009a85175e2d02718/docs/HLSD/plugin-permissions.md).

## Windows acceptance

Use the existing [Spare worker](SPARE_TEST_ACCESS.md) and exact binaries from
the table. Record the normal Orca settings/profile file count and aggregate
hash before launching the portable executable with only the isolated datadir
and child-only WebView2 environment. Start with a stock single-nozzle FFF
printer, no print host and two local user copies of a stock PLA preset named
`Phase 1 PLA A` and `Phase 1 PLA B`. Give the two fixtures different saved
nozzle temperatures other than 220°C, and use the same clean printer, process,
slot assignments and nozzle-scaling setting for both export runs.

1. In the isolated GUI, use Calibration → Temperature to select 225–215°C
   for filament slot 1 with automatic nozzle scaling. Slice and export G-code
   through the native GUI. Repeat from equivalent clean inputs using the
   side-loaded [proof plugin](../plugin/orca_phase1_temperature.py). Compare
   both artifacts with the command below. The report retains raw hashes,
   executable command comparison, layer heights, heater setpoints and extrusion
  on successively higher layers in all three temperature bands. It requires
  two distinct files. Capture provenance still comes from the Windows run.
2. With A in slot 1 and B in slot 2, generate the proof, then open B's filament
   settings and keep the original project and slot assignments. If Orca
   prompts about the temporary calibration edits, discard those disposable
   edits through its standard dialog. Apply and verify A’s visible unsaved
   220°C setting, B’s original value and unchanged saved files for both.
3. Generate again from a clean fixture, then reassign slot 1 to B before
   applying. Verify refusal and both presets’ pre-apply settings. Exercise a
   fresh shared-preset run with A assigned to both slots and verify the
   reported shared slots.
4. Exercise Tools permission denial and consent using Orca’s Plugins UI.
   Record the observed Windows permission state and verify that an ungranted
   action cannot generate, export or apply. Keep external MCP off.
5. Close the isolated session without saving the calibration presets. Verify
   that the normal settings/profile aggregate and file count match baseline.

```sh
python3 scripts/orca-phase1-compare.py native-ui.gcode plugin.gcode
```

## Review and limits

The dependency-free suite passed 263 tests, including 20 focused Phase 1
regressions. GPT-6.2 Astra independently passed the source review of the
tested commit and corroborated the Windows artifacts, readbacks, screenshots,
permission states, profile fingerprints and process shutdown.

The scope is one portable Windows build, the recorded single-nozzle fixture,
and a result association in one open plugin panel. The Tools grant remains a
broad upstream permission. The native bindings expose the current slot mapping
and a transaction check against it. They do not supply assignment history, so
a switch away and back between observations falls outside the proof.

During setup the primary Install control opened Orca's public plugin catalog
before Local Install was selected. The proof ran in the signed-out isolated
session with the network plugin unloaded and external MCP disabled. Raw exports
and native captures are retained privately. Their digests are in the evidence
report.

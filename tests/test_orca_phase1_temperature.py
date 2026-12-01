"""Host-contract regression tests. Native Windows qualification is separate."""

import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin" / "orca_phase1_temperature.py"
COMPARATOR = ROOT / "scripts" / "orca-phase1-compare.py"
PROJECT = "Nozzle temperature test"
TOWER = "temperature_tower"
DATA = r"C:\Phase1\AppData\Local\HelixOrcaCalibration\phase1-2aeb1488\data"
PRESET_A = "Phase 1 PLA A"
PRESET_B = "Phase 1 PLA B"


class ToolError(Exception):
    def __init__(self, code):
        self.details = {"code": code}


class Host:
    def __init__(self):
        self.calls = []
        self.data = DATA
        self.names = [PRESET_A, PRESET_B]
        self.edited = PRESET_A
        self.saved = {PRESET_A: "210", PRESET_B: "205"}
        self.values = self.saved.copy()
        self.tower = 440
        self.tower_name = TOWER
        self.filament = 1
        self.allow_readback = True
        self.slice_state = "done"
        self.slice_job = False
        self.export_state = "ok"
        self.allow_tools = True
        self.post_process = ""
        self.bind_target = None
        self.mutate_at_commit = False
        self.begin_update = Mock(side_effect=self.bind)
        self.tools = SimpleNamespace(call=self.call, ToolError=ToolError)
        self.plugin = SimpleNamespace(storage=lambda: DATA + r"\orca_plugins\plugin-data\proof")
        self.preset = SimpleNamespace(filament=SimpleNamespace(begin_update=self.begin_update))

    def call(self, name, args):
        self.calls.append((name, args))
        if not self.allow_tools:
            raise ToolError("tools_not_allowed")
        if name == "app_state":
            return {
                "platform": "windows", "config_folder": self.data, "printer_technology": "FFF",
                "project": {"name": PROJECT},
                "network_plugin": {"loaded": False}, "mcp": {"serving": False},
                "account": {"signed_in": False, "bambu_signed_in": False},
            }
        if name == "filament_list":
            return {
                "filaments": [
                    {"filament_slot": slot, "preset": preset, "mixed": False}
                    for slot, preset in enumerate(self.names, 1)
                ],
            }
        if name == "preset_list":
            return {"items": [{"name": preset, "user": True} for preset in self.saved]}
        if name == "settings_get":
            key, = args["keys"]
            value = self.post_process if key == "post_process" else self.values[self.edited]
            return {"items": [{"key": key, "value": value}]}
        if name == "object_list":
            tower = {"id": self.tower, "name": self.tower_name, "filament": self.filament}
            return {"plates": [{"index": 0, "objects": [tower]}], "outside": []}
        if name == "calibration_generate_test":
            return {
                "test": "temperature", "params": {"start": 225, "end": 215, "auto_scale": True},
                "objects": 1, "plates": 1, "names": [TOWER], "project": PROJECT,
                "presets_changed": {"filament": {"filament_slot": 1, "name": self.names[0]}},
            }
        if name == "plate_slice" and self.slice_job:
            return {"status": "running", "job": "test-slice"}
        if name in ("plate_slice", "app_wait"):
            return {
                "status": self.slice_state,
                "plates": [{"index": 0, "outcome": "ok", "layers": 150}],
            }
        if name == "project_export":
            return {"export": self.export_state, "path": args["path"]}
        raise AssertionError(f"Unexpected native call {name}")

    def bind(self, *, slot_number):
        target = self.bind_target or self.names[slot_number - 1]
        self.edited = target
        staged = {}
        self.transaction = SimpleNamespace(target_name=target, slot_number=slot_number)

        def commit():
            if self.mutate_at_commit:
                self.names[0] = PRESET_B
            if self.names[slot_number - 1] != target:
                raise RuntimeError("Stale slot mapping")
            self.values[target] = staged["nozzle_temperature"]
            self.allow_tools = self.allow_readback
            return SimpleNamespace(
                target_name=target, slot_number=slot_number, slot_assignment_changed=False,
                keys=list(staged), dirty=self.values[target] != self.saved[target],
                shared_slots=[i for i, name in enumerate(self.names, 1) if name == target],
            )

        self.transaction.set = Mock(side_effect=staged.__setitem__)
        self.transaction.commit = Mock(side_effect=commit)
        return self.transaction


class TemperatureProofTests(unittest.TestCase):
    def setUp(self):
        self.host = Host()
        orca = SimpleNamespace(
            host=self.host, plugin=lambda cls: cls, base=object,
            script=SimpleNamespace(ScriptPluginCapabilityBase=object),
        )
        spec = importlib.util.spec_from_file_location("orca_phase1_test_plugin", PLUGIN)
        module = importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules", {"orca": orca}):
            spec.loader.exec_module(module)
        self.proof = module.Proof(lambda: False)
        environment = patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Phase1\AppData\Local"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_native_sequence_waits_for_slice_and_keeps_origin_after_export(self):
        self.host.slice_job = True
        self.assertIn("Exported temperature-225-215-", self.proof.generate())
        commands = [(name, args) for name, args in self.host.calls if name in (
            "calibration_generate_test", "plate_slice", "app_wait", "project_export",
        )]
        self.assertEqual([name for name, _ in commands], [
            "calibration_generate_test", "plate_slice", "app_wait", "project_export",
        ])
        self.assertEqual(commands[0][1], {
            "test": "temperature", "start": 225, "end": 215, "auto_scale": True,
            "filament_slot": 1,
        })
        self.assertEqual(commands[2][1]["job"], "test-slice")
        self.assertTrue(commands[3][1]["path"].startswith(DATA + "\\"))
        self.assertEqual(self.proof.origin, (PRESET_A, self.host.tower))

    def test_superseded_slice_never_exports_or_arms_apply(self):
        self.host.slice_state = "superseded"
        with self.assertRaisesRegex(RuntimeError, "did not finish slicing"):
            self.proof.generate()
        self.assertNotIn("project_export", [name for name, _ in self.host.calls])
        self.assertIsNone(self.proof.origin)

    def test_superseded_export_leaves_apply_disarmed(self):
        self.host.export_state = "superseded"
        with self.assertRaisesRegex(RuntimeError, "did not confirm export"):
            self.proof.generate()
        self.assertIsNone(self.proof.origin)

    def test_rejects_substituted_object_before_slicing(self):
        self.host.tower_name = "Unrelated model"
        with self.assertRaisesRegex(RuntimeError, "does not match the generation receipt"):
            self.proof.generate()
        self.assertNotIn("plate_slice", [name for name, _ in self.host.calls])
        self.assertIsNone(self.proof.origin)

    def test_rejects_model_on_another_filament_before_slicing(self):
        self.host.filament = 2
        with self.assertRaisesRegex(RuntimeError, "one native Temperature tower"):
            self.proof.generate()
        self.assertNotIn("plate_slice", [name for name, _ in self.host.calls])

    def test_applies_only_to_original_preset_after_active_selection_changes(self):
        self.proof.generate()
        self.host.edited = PRESET_B
        receipt = self.proof.apply()
        self.host.begin_update.assert_called_once_with(slot_number=1)
        self.assertEqual(self.host.names, [PRESET_A, PRESET_B])
        self.assertEqual(self.host.edited, PRESET_A)
        self.assertEqual(self.host.values, {PRESET_A: "220", PRESET_B: "205"})
        self.assertEqual(self.host.saved, {PRESET_A: "210", PRESET_B: "205"})
        self.assertIn("modified and unsaved", receipt)
        self.assertIsNone(self.proof.origin)

    def test_readback_denial_reports_committed_edit(self):
        self.proof.generate()
        self.host.allow_readback = False
        receipt = self.proof.apply()
        self.assertIn(f"Orca committed the edit to {PRESET_A}", receipt)
        self.assertEqual(self.host.values[PRESET_A], "220")
        self.assertIsNone(self.proof.origin)

    def test_refuses_existing_reassignment_before_binding(self):
        self.proof.generate()
        self.host.names = [PRESET_B, PRESET_A]
        with self.assertRaisesRegex(RuntimeError, "originating slot or tower changed"):
            self.proof.apply()
        self.host.begin_update.assert_not_called()
        self.assertEqual(self.host.values, self.host.saved)
        self.assertIsNone(self.proof.origin)

    def test_refuses_different_transaction_target_before_staging(self):
        self.proof.generate()
        self.host.bind_target = PRESET_B
        with self.assertRaisesRegex(RuntimeError, "bound a different filament"):
            self.proof.apply()
        self.host.transaction.set.assert_not_called()
        self.host.transaction.commit.assert_not_called()

    def test_commit_refuses_reassignment_after_staging(self):
        self.proof.generate()
        self.host.mutate_at_commit = True
        with self.assertRaisesRegex(RuntimeError, "Stale slot mapping"):
            self.proof.apply()
        self.assertEqual(self.host.values, self.host.saved)
        self.assertIsNone(self.proof.origin)

    def test_reports_every_slot_sharing_the_edited_disposable_preset(self):
        self.host.names = [PRESET_A, PRESET_A]
        self.proof.generate()
        self.assertIn("Affects filament slots 1, 2.", self.proof.apply())
        self.assertEqual(self.host.values[PRESET_A], "220")

    def test_permission_denial_and_normal_data_directory_prevent_mutation(self):
        self.host.allow_tools = False
        with self.assertRaises(ToolError):
            self.proof.generate()
        self.host.allow_tools = True
        self.host.data = r"C:\Phase1\AppData\Roaming\OrcaSlicer"
        with self.assertRaisesRegex(RuntimeError, "isolated Phase 1 Windows nightly"):
            self.proof.generate()
        self.assertEqual([name for name, _ in self.host.calls], ["app_state", "app_state"])

    def test_refuses_configured_post_processing_before_generation(self):
        self.host.post_process = "custom post-processing script"
        with self.assertRaisesRegex(RuntimeError, "no post-processing scripts"):
            self.proof.generate()
        self.assertNotIn("calibration_generate_test", [name for name, _ in self.host.calls])


class ArtifactComparisonTests(unittest.TestCase):
    PRINTED = (
        "M104 S150\nM109 S225\n;Z:0.2\nG1 X4 Y5 E1\n"
        ";Z:10.2\nM104 S220\nG1 X5 Y6 E2\n"
        ";Z:20.2\nM104 S215\nG1 X6 Y7 E3\nM104 S0\n"
    )

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.native = Path(temp.name) / "native.gcode"
        self.plugin = Path(temp.name) / "plugin.gcode"
        spec = importlib.util.spec_from_file_location("orca_phase1_compare", COMPARATOR)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_independent_artifacts_may_differ_only_in_comments(self):
        self.native.write_text("; native header\n" + self.PRINTED)
        self.plugin.write_text("; plugin header\n" + self.PRINTED)
        report = self.module.compare(self.native, self.plugin)
        self.assertTrue(report["pass"])
        self.assertFalse(report["identical_bytes"])

    def test_rejects_aliases_to_same_file(self):
        self.native.write_text(self.PRINTED)
        self.plugin.hardlink_to(self.native)
        report = self.module.compare(self.native, self.plugin)
        self.assertFalse(report["pass"])
        self.assertFalse(report["distinct_artifacts"])

    def test_rejects_heater_commands_without_extrusion(self):
        for path in (self.native, self.plugin):
            path.write_text(";Z:0.2\nM104 S225\n;Z:10.2\nM104 S220\n;Z:20.2\nM104 S215\n")
        report = self.module.compare(self.native, self.plugin)
        self.assertFalse(report["pass"])
        self.assertTrue(report["expected_temperature_bands"])
        self.assertFalse(report["same_printed_bands"])

    def test_rejects_all_bands_printed_on_one_layer(self):
        program = self.PRINTED.replace(";Z:10.2\n", "").replace(";Z:20.2\n", "")
        for path in (self.native, self.plugin):
            path.write_text(program)
        self.assertFalse(self.module.compare(self.native, self.plugin)["pass"])

    def test_rejects_constant_or_retracting_absolute_extrusion(self):
        prologue = "M82\nG92 E6\nG1 E10\n"
        no_deposit = self.PRINTED.replace(" E1\n", " E10\n")
        no_deposit = no_deposit.replace(" E2\n", " E10\n").replace(" E3\n", " E9\n")
        for path in (self.native, self.plugin):
            path.write_text(prologue + no_deposit)
        report = self.module.compare(self.native, self.plugin)
        self.assertFalse(report["pass"])
        self.assertFalse(report["same_printed_bands"])

    def test_relative_extrusion_with_retractions_and_position_reset(self):
        program = self.PRINTED.replace(" E2\n", " E1\n").replace(" E3\n", " E1\n")
        program = "M83\n" + program.replace("M104 S220\n", "M104 S220\nG92 E0\nG1 E-1\nG1 E1\n")
        for path in (self.native, self.plugin):
            path.write_text(program)
        self.assertTrue(self.module.compare(self.native, self.plugin)["pass"])

    def test_rejects_different_toolpath(self):
        self.native.write_text(self.PRINTED)
        self.plugin.write_text(self.PRINTED.replace("G1 X5 Y6 E2", "G1 X9 Y6 E2"))
        report = self.module.compare(self.native, self.plugin)
        self.assertFalse(report["pass"])
        self.assertIsNotNone(report["first_different_executable_command"])


if __name__ == "__main__":
    unittest.main()

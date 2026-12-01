"""Phase 2 host-contract tests. Spare GUI acceptance is separate."""
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SESSION = "1" * 32
A, B = "Phase 1 PLA A", "Phase 1 PLA B"


class ToolError(Exception):
    pass


def load_plugin():
    orca = SimpleNamespace(
        plugin=lambda cls: cls, base=object,
        script=SimpleNamespace(ScriptPluginCapabilityBase=object),
        host=SimpleNamespace(tools=SimpleNamespace(ToolError=ToolError)),
    )
    spec = spec_from_file_location("temperature_roundtrip", ROOT / "plugin/orca_phase2_temperature.py")
    plugin = module_from_spec(spec)
    with patch.dict("sys.modules", {"orca": orca}):
        spec.loader.exec_module(plugin)
    return plugin


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self.plugin = load_plugin()
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.original = {
            "names": {"filament": A, "printer": "Disposable printer", "process": "Disposable process"},
            "edited": {
                "filament": {"nozzle_temperature": "210", "nozzle_temperature_initial_layer": "214",
                             "filament_flow_ratio": "0.97"},
                "process": {"post_process": "", "initial_layer_print_height": "0.24"},
                "printer": {"belt_printer": "0", "resonance_avoidance": "1", "nozzle_volume_type": "Standard"},
            },
        }
        self.original["saved"] = deepcopy(self.original["edited"])
        self.original["saved"]["printer"].pop("nozzle_volume_type")
        self.edited = deepcopy(self.original)
        self.project = Path(temporary.name) / "origin.3mf"
        self.target = A
        self.active = A
        self.slot_map = {"1": A, "2": B}
        self.commits = 0
        self.restore_commits = []
        self.proof = self.plugin.RoundTrip.__new__(self.plugin.RoundTrip)
        self.proof.storage = Path(temporary.name)
        self.proof.fixture = self.project
        self.proof.session = SESSION
        self.proof.isolated = Mock()
        self.proof.is_closed = lambda: False
        self.proof.snapshot = lambda **kwargs: deepcopy(self.edited)
        self.proof.target = lambda: self.target
        self.proof.active_filament = lambda: self.active
        self.proof.slots = lambda: dict(self.slot_map)
        self.proof.tower = lambda: {"id": 44, "name": "Temperature tower"}
        self.proof.settings = lambda kind, **kwargs: dict(self.edited["edited"][kind])
        self.proof.call = Mock(side_effect=self.call)
        self.proof.journal = None
        self.begin_update = Mock(side_effect=self.begin)
        self.plugin.orca.host.preset = SimpleNamespace(
            filament=SimpleNamespace(begin_update=self.begin_update),
            process=SimpleNamespace(begin_update=lambda: self.begin("process")),
            printer=SimpleNamespace(begin_update=lambda: self.begin("printer")),
        )
        self.request = {
            "schema": self.plugin.SCHEMA, "session": SESSION, "sequence": 1,
            "phase": "requested", "job": SESSION + "-1", "start": 225, "end": 215,
        }

    def call(self, command, **args):
        if command == "app_state":
            return {
                "project": {"name": self.project.stem, "path": str(self.project), "dirty": False},
                "presets": self.original["names"],
            }
        if command == "calibration_generate_test":
            self.edited["edited"]["filament"].update(
                nozzle_temperature="225", nozzle_temperature_initial_layer="225")
            self.edited["edited"]["printer"]["resonance_avoidance"] = "0"
            self.edited["edited"]["process"]["initial_layer_print_height"] = "0.2"
            self.project = self.project.with_name("Native temperature.3mf")
            return {
                "project": self.project.stem, "test": "temperature", "params": {"start": 225, "end": 215},
                "presets_changed": {
                    "filament": {"name": A, "filament_slot": 1, "changes": {
                        "nozzle_temperature": "225", "nozzle_temperature_initial_layer": "225"}},
                    "printer": {"name": "Disposable printer", "changes": {"resonance_avoidance": "0"}},
                    "process": {"name": "Disposable process", "changes": {"initial_layer_print_height": "0.2"}},
                },
                "names": ["Temperature tower"],
            }
        if command == "plate_slice":
            return {"status": "done", "plates": [{"index": 0, "outcome": "ok", "layers": 150}]}
        if command == "project_export":
            Path(args["path"]).write_bytes(b"; native test fixture\n")
            return {"export": "ok", "path": args["path"]}
        if command == "project_open":
            self.project = Path(args["path"])
            return {"opened": "project"}
        raise AssertionError(command)

    def begin(self, kind="filament", **scope):
        slot = 1 if kind == "filament" else -1
        self.assertEqual(scope, {"slot_number": 1} if kind == "filament" else {})
        target = self.target if kind == "filament" else self.original["names"][kind]
        if kind == "filament":
            self.active = target
        staged = {}

        def commit():
            if kind == "filament" and target != self.target:
                raise RuntimeError("Stale slot mapping")
            if self.project == self.proof.fixture:
                self.commits += 1
            else:
                self.restore_commits.append(kind)
            self.edited["edited"][kind].update(staged)
            preset_values = dict(self.edited["edited"][kind])
            if kind == "printer":
                preset_values.pop("nozzle_volume_type")
            dirty = preset_values != self.original["saved"][kind]
            return SimpleNamespace(target_name=target, slot_number=slot, keys=list(staged),
                                   slot_assignment_changed=False, dirty=dirty, shared_slots=[1])

        return SimpleNamespace(target_name=target, slot_number=slot, set=staged.__setitem__, commit=commit)

    def message(self, message):
        self.plugin.write_record(self.proof.storage / "screen.json", message)

    def generate(self):
        self.message(self.request)
        self.proof.tick()
        self.assertEqual(self.proof.journal["phase"], "ready")
        self.begin_update.reset_mock()
        return {**self.request, "phase": "chosen", "value": 220,
                "completion": self.proof.journal["file"],
                **{key: self.proof.journal[key] for key in ("file", "digest", "bytes")}}

    def test_native_export_is_ready_only_after_original_settings_are_restored(self):
        self.generate()
        self.assertEqual(self.edited, self.original)
        self.assertEqual(self.proof.journal["origin"], self.original)
        self.assertEqual(self.proof.journal["layers"], 150)
        calls = [call.args[0] for call in self.proof.call.call_args_list]
        self.assertLess(calls.index("project_export"), calls.index("project_open"))
        self.assertEqual(self.restore_commits, ["filament", "process", "printer"])

    def test_unrelated_edited_printer_setting_refuses_the_clean_fixture(self):
        self.edited["edited"]["printer"]["resonance_avoidance"] = "0"
        self.message(self.request)
        self.proof.tick()
        self.assertEqual(self.proof.journal["phase"], "failed")
        self.assertNotIn("calibration_generate_test", [call.args[0] for call in self.proof.call.call_args_list])

    def test_windows_settings_inventory_accepts_identical_duplicate_rows(self):
        rows = [{"key": "resonance_avoidance", "value": "0"}] * 2
        self.proof.call = Mock(return_value={"items": rows, "total": 2, "offset": 0})
        values = self.plugin.RoundTrip.settings(self.proof, "printer")
        self.assertEqual(values, {"resonance_avoidance": "0"})

    def test_settings_inventory_rejects_conflicting_or_incomplete_rows(self):
        rows = [{"key": "resonance_avoidance", "value": "0"},
                {"key": "resonance_avoidance", "value": "1"}]
        self.proof.call = Mock(return_value={"items": rows, "total": 2, "offset": 0})
        with self.assertRaisesRegex(RuntimeError, "conflicting values"):
            self.plugin.RoundTrip.settings(self.proof, "printer")
        self.proof.call.return_value["total"] = 3
        with self.assertRaisesRegex(RuntimeError, "did not return all"):
            self.plugin.RoundTrip.settings(self.proof, "printer")

    def test_temporary_cleanup_preserves_unexpected_user_edit(self):
        original_call = self.call

        def edit(command, **args):
            result = original_call(command, **args)
            if command == "plate_slice":
                self.edited["edited"]["filament"]["filament_flow_ratio"] = "0.95"
            return result

        self.proof.call.side_effect = edit
        self.message(self.request)
        self.proof.tick()
        self.assertEqual(self.proof.journal["phase"], "failed")
        self.assertEqual(self.restore_commits, [])
        self.assertEqual(self.edited["edited"]["filament"]["filament_flow_ratio"], "0.95")

    def test_changed_temporary_key_value_blocks_cleanup(self):
        original_call = self.call

        def edit(command, **args):
            result = original_call(command, **args)
            if command == "project_export":
                self.edited["edited"]["filament"]["nozzle_temperature"] = "224"
            return result

        self.proof.call.side_effect = edit
        self.message(self.request)
        self.proof.tick()
        self.assertEqual(self.proof.journal["phase"], "failed")
        self.assertEqual(self.edited["edited"]["filament"]["nozzle_temperature"], "224")
        self.assertNotIn("project_open", [call.args[0] for call in self.proof.call.call_args_list])

    def test_result_checks_exact_artifact_then_applies_only_normal_temperature_once(self):
        chosen = self.generate()
        for invalid in (
            {**chosen, "digest": "2" * 64},
            {**chosen, "completion": "arbitrary.gcode"},
            {**chosen, "value": 230},
        ):
            self.message(invalid)
            self.assertIn("Ignored", self.proof.tick())
        self.begin_update.assert_not_called()

        self.message(chosen)
        self.active = B
        self.assertIn("modified and unsaved", self.proof.tick())
        self.assertEqual(self.active, A)
        self.proof.journal = self.plugin.read_record(self.proof.storage / "journal.json")
        self.proof.tick()
        expected = deepcopy(self.original)
        expected["edited"]["filament"]["nozzle_temperature"] = "220"
        self.assertEqual(self.edited, expected)
        self.assertEqual(self.commits, 1)
        self.begin_update.assert_called_once_with(slot_number=1)

    def test_slot_reassignment_refuses_and_duplicate_does_not_retarget(self):
        chosen = self.generate()
        self.target = self.slot_map["1"] = B
        self.message(chosen)
        self.assertIn("refused", self.proof.tick())
        self.assertEqual(self.proof.journal["phase"], "refused")
        self.target = self.slot_map["1"] = A
        self.proof.tick()
        self.begin_update.assert_not_called()

    def test_restart_after_delivery_reports_missing_edit_without_replay(self):
        self.message(self.generate())
        self.proof.tick()
        self.edited = deepcopy(self.original)
        self.proof.journal = self.plugin.read_record(self.proof.storage / "journal.json")
        self.assertIn("unsaved edit is absent", self.proof.tick())
        receipt = self.plugin.read_record(self.proof.storage / "orca.json")
        self.assertIs(receipt["live"], False)
        self.assertEqual(self.commits, 1)

    def test_historical_readback_keeps_live_result_after_an_unrelated_edit(self):
        self.message(self.generate())
        self.proof.tick()
        self.edited["edited"]["filament"]["filament_flow_ratio"] = "0.96"
        self.proof.tick()
        receipt = self.plugin.read_record(self.proof.storage / "orca.json")
        self.assertIs(receipt["live"], True)
        self.assertEqual(self.commits, 1)

    def test_interrupted_commit_is_never_replayed(self):
        self.message(self.generate())
        self.proof.record(phase="applying")
        self.proof.tick()
        self.assertEqual(self.proof.journal["phase"], "uncertain")
        self.begin_update.assert_not_called()

    def test_another_active_filament_during_preparation_prevents_restore(self):
        native_export = self.call

        def switch(command, **args):
            result = native_export(command, **args)
            if command == "project_export":
                self.active = B
            return result

        self.proof.call.side_effect = switch
        self.message(self.request)
        self.proof.tick()
        self.assertEqual(self.proof.journal["phase"], "failed")
        self.assertEqual(self.restore_commits, [])

    def test_slot_change_during_restore_cannot_write_to_the_new_preset(self):
        def interleave(**target):
            tx = self.begin(**target)
            commit = tx.commit

            def change_slot_and_commit():
                self.target = self.slot_map["1"] = B
                return commit()

            tx.commit = change_slot_and_commit
            return tx

        self.begin_update.side_effect = interleave
        self.message(self.request)
        self.proof.tick()
        self.assertEqual(self.proof.journal["phase"], "failed")
        self.assertEqual(self.restore_commits, [])
        self.assertEqual(self.edited["edited"]["filament"]["nozzle_temperature"], "225")
        self.assertEqual(self.edited["saved"], self.original["saved"])


if __name__ == "__main__":
    unittest.main()

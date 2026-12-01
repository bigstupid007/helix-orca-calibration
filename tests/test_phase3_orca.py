from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SESSION = "a" * 32
ORIGIN = "Phase 3 ASA"
OTHER = "Phase 3 other disposable filament"


class ToolError(Exception):
    pass


def load_plugin():
    orca = SimpleNamespace(
        plugin=lambda cls: cls, base=object,
        script=SimpleNamespace(ScriptPluginCapabilityBase=object),
        host=SimpleNamespace(tools=SimpleNamespace(ToolError=ToolError)),
    )
    spec = spec_from_file_location("temperature_phase3", ROOT / "plugin/orca_phase3_temperature.py")
    plugin = module_from_spec(spec)
    with patch.dict("sys.modules", {"orca": orca}):
        spec.loader.exec_module(plugin)
    return plugin


class Phase3OrcaTests(unittest.TestCase):
    def setUp(self):
        self.plugin = load_plugin()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.proof = self.plugin.RoundTrip.__new__(self.plugin.RoundTrip)
        self.proof.storage = Path(folder.name)
        self.proof.fixture = self.proof.storage / "origin.3mf"
        self.proof.session = SESSION
        self.proof.authority = {"session": SESSION, "start": 270, "end": 260}
        self.proof.isolated = Mock()
        self.proof.is_closed = lambda: False
        self.proof.call = Mock(return_value={"project": {"path": str(self.proof.fixture)}})
        filament = {"nozzle_temperature": "260", "nozzle_temperature_initial_layer": "265", "flow_ratio": "0.98"}
        self.origin = {
            "names": {"filament": ORIGIN, "printer": "Phase 3 Voron", "process": "Phase 3 process"},
            "saved": {"filament": dict(filament)},
            "edited": {"filament": dict(filament)},
        }
        self.slots = {"1": ORIGIN, "2": OTHER}
        self.snapshot = deepcopy(self.origin)
        self.proof.snapshot = lambda: deepcopy(self.snapshot)
        self.proof.slots = lambda: dict(self.slots)
        self.proof.target = lambda: self.slots["1"]
        self.proof.active_filament = lambda: OTHER
        self.request = {
            "schema": self.plugin.SCHEMA, **self.proof.authority,
            "job": SESSION + "-1", "sequence": 1,
        }
        file = "phase3-" + SESSION + "-1-" + "c" * 64 + ".gcode"
        self.ready = dict(self.request, phase="ready", file=file, digest="c" * 64,
                          bytes=914428, origin=self.origin, origin_slots=dict(self.slots))
        self.result = dict(self.request, phase="chosen", file=file, digest="c" * 64, bytes=914428,
                           completion=file, value=270, history_job_id="00002C", history_verified=True)
        self.proof.journal = self.ready
        tx = SimpleNamespace(target_name=ORIGIN, slot_number=1, set=Mock(), commit=Mock(side_effect=self.commit))
        self.tx = tx
        self.begin = Mock(return_value=tx)
        self.plugin.orca.host.preset = SimpleNamespace(filament=SimpleNamespace(begin_update=self.begin))

    def commit(self):
        self.snapshot["edited"]["filament"]["nozzle_temperature"] = "270"
        return SimpleNamespace(
            target_name=ORIGIN, slot_number=1, keys=["nozzle_temperature"],
            slot_assignment_changed=False, dirty=True, shared_slots=[1],
        )

    def test_selected_material_range_and_single_request_are_required(self):
        self.assertEqual(self.plugin.validate_message(self.request, self.proof.authority), 1)
        for changes in ({"start": 225, "end": 215}, {"sequence": 2, "job": SESSION + "-2"}):
            with self.assertRaises(ValueError):
                self.plugin.validate_message(dict(self.request, **changes), self.proof.authority)

    def test_history_proof_is_required_before_native_write(self):
        for changes in ({"history_verified": False}, {"history_job_id": "000000"}, {"digest": "f" * 64}):
            self.assertIn("Ignored", self.proof.apply(dict(self.result, **changes)))
        self.begin.assert_not_called()

    def test_native_write_targets_origin_while_other_preset_is_active(self):
        self.assertIn("modified and unsaved", self.proof.apply(self.result))
        self.begin.assert_called_once_with(slot_number=1)
        self.tx.set.assert_called_once_with("nozzle_temperature", "270")
        self.assertEqual(self.snapshot["saved"], self.origin["saved"])
        self.assertEqual(self.snapshot["edited"]["filament"]["nozzle_temperature_initial_layer"], "265")
        self.assertEqual(self.proof.journal["history_job_id"], "00002C")
        self.assertNotIn("origin_slots", self.plugin.read_record(self.proof.storage / "orca.json"))

    def test_changed_slot_map_refuses_before_native_transaction(self):
        self.slots["2"] = ORIGIN
        with self.assertRaisesRegex(RuntimeError, "Result refused"):
            self.proof.apply(self.result)
        self.begin.assert_not_called()

    def test_discard_and_exact_replay_do_not_reapply(self):
        self.proof.apply(self.result)
        self.snapshot = deepcopy(self.origin)
        self.plugin.write_record(self.proof.storage / "screen.json", self.result)
        self.assertIn("unsaved edit is absent", self.proof.tick())
        self.assertEqual(self.snapshot, self.origin)
        self.tx.commit.assert_called_once()

    def test_owner_can_choose_the_original_without_a_spurious_refusal(self):
        result = dict(self.result, value=260)
        self.assertIn("already uses 260°C", self.proof.apply(result))
        self.begin.assert_not_called()
        self.assertEqual(self.proof.journal["phase"], "unchanged")
        self.assertEqual(self.proof.journal["history_job_id"], "00002C")
        self.assertEqual(self.snapshot, self.origin)

    def test_only_the_active_extrusion_variant_changes(self):
        self.origin["edited"]["printer"] = {"printer_extruder_variant": '"Direct Drive Standard"'}
        filament = self.origin["edited"]["filament"]
        filament.update(nozzle_temperature="260,257,265", nozzle_temperature_initial_layer="264,257,263",
                        filament_extruder_variant='"Direct Drive Standard";"High Flow";"Bowden"')
        self.origin["saved"] = deepcopy(self.origin["edited"])
        self.snapshot = deepcopy(self.origin)

        def commit():
            result = self.commit()
            self.snapshot["edited"]["filament"]["nozzle_temperature"] = "270,257,265"
            return result

        self.tx.commit.side_effect = commit
        self.assertIn("modified and unsaved", self.proof.apply(self.result))
        self.tx.set.assert_called_once_with("nozzle_temperature", "270,257,265")
        self.assertEqual(self.snapshot["edited"]["filament"]["nozzle_temperature_initial_layer"], "264,257,263")
        self.assertEqual(self.snapshot["saved"], self.origin["saved"])
        self.assertIs(self.plugin.read_record(self.proof.storage / "orca.json")["live"], True)

    def test_missing_active_variant_refuses_before_native_write(self):
        self.origin["edited"]["printer"] = {"printer_extruder_variant": '"Bowden"'}
        self.origin["edited"]["filament"].update(
            nozzle_temperature="260,257", filament_extruder_variant='"Standard";"High Flow"')
        self.snapshot = deepcopy(self.origin)
        with self.assertRaisesRegex(RuntimeError, "did not identify one filament temperature"):
            self.proof.apply(self.result)
        self.begin.assert_not_called()

    def test_historical_ack_does_not_retarget_the_same_variant_index(self):
        self.origin["edited"]["printer"] = {"printer_extruder_variant": '"Standard"'}
        filament = self.origin["edited"]["filament"]
        filament.update(nozzle_temperature="260,257", filament_extruder_variant='"Standard";"High Flow"')
        self.origin["saved"] = deepcopy(self.origin["edited"])
        self.snapshot = deepcopy(self.origin)
        self.proof.journal = dict(self.ready, phase="applied", value=270, message="Historical edit.")
        self.snapshot["edited"]["printer"]["printer_extruder_variant"] = '"Bowden"'
        self.snapshot["edited"]["filament"].update(
            nozzle_temperature="270,257", filament_extruder_variant='"Bowden";"High Flow"')
        self.assertIn("unavailable", self.proof.historical_status())
        self.assertIsNone(self.plugin.read_record(self.proof.storage / "orca.json")["live"])

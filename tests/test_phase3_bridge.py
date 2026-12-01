from dataclasses import asdict
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from integration.phase3.history import AwaitingStatus, JobIdentityError, OpenWitness, WorkWitness, qualify_file
from integration.phase3.moonraker import PrinterBusy
from test_phase3_history import (
    ACTIVE_METADATA, COMPLETE, COMPLETE_STATS, DATA, DIGEST, FILE, FRESH_JOB, PREVIOUS, PRINTING, READY_METADATA,
    buffer, event, listing,
)


SPEC = spec_from_file_location("phase3_live", Path(__file__).resolve().parents[1] / "scripts/phase3-live.py")
BRIDGE = module_from_spec(SPEC)
SPEC.loader.exec_module(BRIDGE)


class BridgePreflightTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.authority = {
            "schema": BRIDGE.SCHEMA, "session": "b" * 32, "start": 270, "end": 260, "current": "260",
            "profiles": {"filament": "Phase 3 ASA"}, "hostname": "fixture", "lan_address": "192.168.1.20",
            "moonraker": "d5ee171", "active_spool": 7, "printer_config_sha256": "f" * 64,
        }
        BRIDGE.save(self.path / "authority.json", self.authority)
        self.run = BRIDGE.Run(self.path)
        self.run.voron = Mock()
        self.run.voron.spool.return_value = 7
        self.run.voron.status.return_value = {"state": "standby", "filename": ""}
        self.run.voron.history.return_value = listing(PREVIOUS)
        self.run.voron.metadata.return_value = READY_METADATA
        self.store = buffer(event(10, "Idle"))
        self.run.voron.gcode_responses.return_value = self.store
        self.log = b"prior status\n" * 70
        self.run.voron.klippy_log.side_effect = lambda offset: (offset, self.log[offset:])
        file = qualify_file(FILE, DIGEST, len(DATA), DATA, READY_METADATA, listing(PREVIOUS))
        self.artifact = {
            "file": file.name, "digest": file.digest, "bytes": file.size,
            "metadata_uuid": file.metadata_uuid, "modified": file.uploaded_at,
        }
        self.run.record(
            phase="ready", fence=asdict(file), artifact=self.artifact,
            open_witness=asdict(OpenWitness.before_upload(self.store)),
            work_witness=asdict(WorkWitness.before_upload(0, self.log)),
        )

    def screen(self, phase, **values):
        return {**self.run.request, **self.artifact, "phase": phase, **values}

    def test_visible_ready_follows_durable_independent_screen_acknowledgment(self):
        self.run.observe(self.screen("requested"))
        self.assertIs(self.run.voron.event.call_args.args[0]["owner_ready"], False)
        self.assertNotIn("screen_ready", BRIDGE.load(self.run.journal))

        def observe_event(payload):
            self.assertIs(BRIDGE.load(self.run.journal)["screen_ready"], True)
            self.assertIs(payload["owner_ready"], True)

        self.run.voron.event.side_effect = observe_event
        self.run.observe(self.screen("verified"))

    def test_authority_cannot_change_during_the_same_job(self):
        BRIDGE.save(self.path / "authority.json", dict(self.authority, active_spool=12))
        with self.assertRaisesRegex(ValueError, "existing journal"):
            BRIDGE.Run(self.path)

    def test_busy_second_idle_read_suppresses_ready_without_blocking_watch(self):
        self.run.record(screen_ready=True)
        self.run.voron.screen.return_value = self.screen("ready")
        self.run.voron.status.side_effect = [
            {"state": "standby", "filename": ""}, PrinterBusy("printing"),
        ]
        self.assertIn("changed", self.run.tick())
        self.assertEqual(BRIDGE.load(self.run.journal)["phase"], "ready")
        self.run.voron.event.assert_not_called()

    def test_failure_or_wrong_native_uid_cannot_publish_completion(self):
        self.run.record(screen_ready=True, owner_ready_seen=True, started="00002B")
        self.run.voron.status.return_value = COMPLETE_STATS
        self.run.voron.history.return_value = listing(COMPLETE, PREVIOUS)
        self.run.voron.job.return_value = COMPLETE
        self.run.voron.metadata.return_value = ACTIVE_METADATA
        self.run.voron.file.return_value = DATA
        self.run.voron.gcode_responses.return_value = buffer(
            *self.store["gcode_store"], event(11, f"File opened:{FILE} Size:{len(DATA)}"),
            event(12, "File selected"), event(13, "Done printing file"),
        )
        self.log += (
            f"Starting SD card print (position 0)\nFinished SD card print\n"
            f"Exiting SD card print (position {len(DATA)})\n"
        ).encode()
        for phase, values in (("failed", {}), ("printing", {"history_job_id": "00002C"})):
            with self.assertRaises(JobIdentityError):
                self.run.observe(self.screen(phase, **values))
        self.run.voron.event.assert_not_called()

    def test_hidden_ack_is_only_eligibility_and_start_waits_for_visible_ready(self):
        self.run.record(screen_ready=True)
        self.run.voron.status.return_value = PRINTING
        self.run.voron.metadata.return_value = ACTIVE_METADATA
        self.run.voron.history.return_value = listing(FRESH_JOB, PREVIOUS)
        self.run.voron.gcode_responses.return_value = buffer(
            *self.store["gcode_store"], event(11, f"File opened:{FILE} Size:{len(DATA)}"),
            event(12, "File selected"),
        )
        self.log += b"Starting SD card print (position 0)\n"
        with self.assertRaisesRegex(AwaitingStatus, "Ready screen receipt"):
            self.run.observe(self.screen("verified"))
        self.assertNotIn("started", BRIDGE.load(self.run.journal))
        self.run.voron.event.assert_not_called()
        self.run.observe(self.screen("ready"))
        self.assertIs(self.run.state["owner_ready_seen"], True)
        self.assertEqual(self.run.state["started"], "00002B")

    def test_reconcile_only_reads_previous_delivery(self):
        self.run.record(phase="done", completion_uid="00002B", value=270)
        self.run.spare = Mock(return_value={"record": self.screen(
            "applied", history_job_id="00002B", value=270, live=False,
        )})
        self.run.reconcile()
        self.run.spare.assert_called_once_with()
        self.assertIs(self.run.voron.event.call_args.args[0]["live"], False)

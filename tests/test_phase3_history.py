import hashlib
import unittest

from integration.phase3.history import AwaitingStatus, JobIdentityError, OpenWitness, WorkWitness, qualify_file


DATA = b"; native Orca export for identity tests\n"
DIGEST = hashlib.sha256(DATA).hexdigest()
FILE = f"phase3-{'b' * 32}-1-{DIGEST}.gcode"
UUID = "78f834d3-c8dd-4c30-af23-fcbd59eb12ad"
MODIFIED = 1796100000.0
PREVIOUS = {"job_id": "00002A", "filename": "other.gcode", "status": "completed"}
FRESH_JOB = {
    "job_id": "00002B", "filename": FILE, "status": "in_progress", "exists": True,
    "start_time": MODIFIED + 2, "end_time": None, "print_duration": 0,
    "metadata": {"uuid": UUID, "size": len(DATA), "modified": MODIFIED},
}
COMPLETE = dict(FRESH_JOB, status="completed", end_time=MODIFIED + 122, print_duration=108.0)
READY_METADATA = {"filename": FILE, **FRESH_JOB["metadata"], "job_id": None}
ACTIVE_METADATA = dict(READY_METADATA, job_id=FRESH_JOB["job_id"])
PRINTING = {"filename": FILE, "state": "printing"}
COMPLETE_STATS = {"filename": FILE, "state": "complete", "print_duration": 108.0}


def listing(*jobs):
    return {"jobs": list(jobs), "count": len(jobs)}


def event(time, message, kind="response"):
    return {"time": time, "message": message, "type": kind}


def buffer(*events):
    return {"gcode_store": list(events)}


class Phase3HistoryTests(unittest.TestCase):
    def setUp(self):
        self.file = qualify_file(FILE, DIGEST, len(DATA), DATA, READY_METADATA, listing(PREVIOUS))

    def complete(self, rows=None, direct=COMPLETE, stats=COMPLETE_STATS, metadata=ACTIVE_METADATA, data=DATA):
        if rows is None:
            rows = listing(COMPLETE, PREVIOUS)
        return self.file.confirm_completion("00002B", rows, direct, stats, metadata, data)

    def test_start_uid_is_pinned_and_recovers_from_a_fresh_read(self):
        started = self.file.observe_start(listing(FRESH_JOB, PREVIOUS), PRINTING, ACTIVE_METADATA)
        self.assertEqual(started, "00002B")
        reloaded = type(self.file)(**vars(self.file))
        self.assertEqual(reloaded.confirm_completion(
            started, listing(COMPLETE, PREVIOUS), COMPLETE.copy(), COMPLETE_STATS, ACTIVE_METADATA, DATA
        ), started)

    def test_two_same_file_starts_are_refused_even_before_progress(self):
        replay = dict(FRESH_JOB, job_id="00002C")
        with self.assertRaisesRegex(JobIdentityError, "multiple executions"):
            self.file.observe_start(listing(replay, FRESH_JOB, PREVIOUS), PRINTING, ACTIVE_METADATA)
        with self.assertRaisesRegex(JobIdentityError, "multiple executions"):
            self.complete(rows=listing(replay, COMPLETE, PREVIOUS))

    def test_rewritten_file_from_stock_preparation_cannot_bind(self):
        self.assertIsNone(self.file.observe_start(
            listing(dict(FRESH_JOB, filename=".helix_temp/rewrite.gcode"), PREVIOUS),
            {"filename": ".helix_temp/rewrite.gcode", "state": "printing"},
            READY_METADATA,
        ))
        with self.assertRaisesRegex(JobIdentityError, "not observed running"):
            self.file.observe_start(listing(FRESH_JOB, PREVIOUS), {"filename": "other.gcode", "state": "printing"},
                                    ACTIVE_METADATA)

    def test_complete_without_an_observed_start_cannot_bind(self):
        with self.assertRaisesRegex(JobIdentityError, "not observed running"):
            self.file.observe_start(listing(COMPLETE, PREVIOUS), COMPLETE_STATS, ACTIVE_METADATA)

    def test_conflicting_sample_times_wait_for_same_job_to_converge(self):
        with self.assertRaises(AwaitingStatus):
            self.file.observe_start(listing(COMPLETE, PREVIOUS), PRINTING, ACTIVE_METADATA)
        with self.assertRaises(AwaitingStatus):
            self.file.observe_start(listing(FRESH_JOB, PREVIOUS), {"state": "standby"}, ACTIVE_METADATA)
        with self.assertRaises(AwaitingStatus):
            self.file.observe_start(listing(PREVIOUS), PRINTING, READY_METADATA)
        with self.assertRaises(AwaitingStatus):
            self.complete(rows=listing(FRESH_JOB, PREVIOUS), direct=FRESH_JOB)
        self.assertEqual(self.complete(), "00002B")

    def test_missing_live_metadata_link_waits_and_wrong_uid_refuses(self):
        with self.assertRaisesRegex(AwaitingStatus, "metadata UID"):
            self.file.observe_start(listing(FRESH_JOB, PREVIOUS), PRINTING, READY_METADATA)
        with self.assertRaisesRegex(JobIdentityError, "different execution"):
            self.file.observe_start(listing(FRESH_JOB, PREVIOUS), PRINTING,
                                    dict(ACTIVE_METADATA, job_id="00002C"))

    def test_stale_or_incomplete_history_and_existing_filename_refuse(self):
        with self.assertRaisesRegex(JobIdentityError, "already recorded"):
            qualify_file(FILE, DIGEST, len(DATA), DATA, READY_METADATA, listing(COMPLETE))
        with self.assertRaisesRegex(JobIdentityError, "boundary is missing"):
            self.complete(rows=listing(COMPLETE))
        with self.assertRaisesRegex(JobIdentityError, "predates the qualified upload"):
            self.file.observe_start(listing(dict(FRESH_JOB, start_time=MODIFIED - 1), PREVIOUS),
                                    PRINTING, ACTIVE_METADATA)

    def test_changed_file_or_disagreeing_history_refuses(self):
        with self.assertRaisesRegex(JobIdentityError, "bytes changed"):
            self.complete(data=bytes(len(DATA)))
        with self.assertRaisesRegex(JobIdentityError, "metadata changed"):
            self.complete(metadata=dict(ACTIVE_METADATA, modified=MODIFIED + 1))
        with self.assertRaisesRegex(JobIdentityError, "reads disagree"):
            self.complete(direct=dict(COMPLETE, status="cancelled"))

    def test_cancelled_or_wrong_live_state_refuses(self):
        cancelled = dict(COMPLETE, status="cancelled")
        with self.assertRaisesRegex(JobIdentityError, "did not complete"):
            self.complete(rows=listing(cancelled, PREVIOUS), direct=cancelled)
        with self.assertRaisesRegex(JobIdentityError, "did not complete"):
            self.complete(stats=dict(COMPLETE_STATS, state="standby"))


class FileOpenWitnessTests(unittest.TestCase):
    def setUp(self):
        self.before = event(10, "Idle")
        self.loaded = event(12, f"File opened:{FILE} Size:{len(DATA)}")
        self.selected = event(13, "File selected")
        self.baseline = OpenWitness.before_upload(buffer(self.before))

    def test_one_file_open_is_stable_across_overlapping_reads_and_resume(self):
        first = self.baseline.advance(FILE, len(DATA), buffer(self.before, self.loaded, self.selected))
        self.assertEqual(first.opens, 1)
        after = first.advance(FILE, len(DATA), buffer(self.selected, event(14, "Resumed")))
        self.assertEqual(after.opens, 1)

    def test_hidden_same_filename_restart_is_refused_even_with_one_history_row(self):
        first = self.baseline.advance(FILE, len(DATA), buffer(self.before, self.loaded))
        with self.assertRaisesRegex(JobIdentityError, "more than once"):
            first.advance(FILE, len(DATA), buffer(self.loaded, self.selected, dict(self.loaded, time=14)))

    def test_missing_anchor_or_clock_jump_cannot_recover_unseen_starts(self):
        with self.assertRaisesRegex(JobIdentityError, "was interrupted"):
            self.baseline.advance(FILE, len(DATA), buffer(self.loaded))
        with self.assertRaisesRegex(JobIdentityError, "malformed"):
            self.baseline.advance(FILE, len(DATA), buffer(self.before, dict(self.loaded, time=1)))

    def test_wrong_case_or_size_is_not_mistaken_for_an_unrelated_load(self):
        for filename, size in ((FILE.upper(), len(DATA)), (FILE, len(DATA) + 1)):
            with self.assertRaisesRegex(JobIdentityError, "different filename or size"):
                self.baseline.advance(FILE, len(DATA), buffer(
                    self.before, event(11, f"File opened:{filename} Size:{size}")
                ))


class KlipperWorkWitnessTests(unittest.TestCase):
    def setUp(self):
        self.log = b"some periodic preflight status\n" * 30
        self.before = WorkWitness.before_upload(0, self.log)
        self.first = b"Starting SD card print (position 0)\n"

    def sample(self, witness, log):
        offset = witness.offset - witness.overlap
        return witness.advance(offset, log[offset:])

    def test_same_working_session_tracks_one_start_and_finish(self):
        log = self.log + self.first
        active = self.sample(self.before, log)
        self.assertEqual(active.starts, 1)
        self.assertFalse(active.finished)
        log += b"Finished SD card print\nExiting SD card print (position 934)\n"
        complete = self.sample(active, log)
        self.assertTrue(complete.finished)
        self.assertEqual(complete.exit_position, 934)

    def test_rewind_or_resume_is_refused_even_if_file_was_only_opened_once(self):
        log = self.log + self.first
        active = self.sample(self.before, log)
        for repeat in (b"0", b"157"):
            with self.assertRaisesRegex(JobIdentityError, "second or noninitial"):
                self.sample(active, log + b"Starting SD card print (position " + repeat + b")\n")
        with self.assertRaisesRegex(JobIdentityError, "exited before"):
            self.sample(active, log + b"Exiting SD card print (position 0)\n")

    def test_rotated_log_cannot_recover_an_unseen_execution(self):
        with self.assertRaisesRegex(JobIdentityError, "interrupted or rotated"):
            self.sample(self.before, b"x" * len(self.log) + self.first)

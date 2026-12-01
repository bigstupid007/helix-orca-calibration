"""Bind a qualified native export to one observed Moonraker execution."""

from dataclasses import dataclass
from hashlib import sha256
import json
import math
import re
from uuid import UUID


MAX_FILE_SIZE = 8 * 1024 * 1024
FILE_SUFFIX = re.compile(r"phase3-[0-9a-f]{32}-[1-9][0-9]{0,2}-([0-9a-f]{64})\.gcode")
JOB_UID = re.compile(r"[0-9A-F]{6,16}")
ACTIVE_STATES = ("printing", "paused")
IDLE_STATES = ("standby", "complete", "cancelled")
HISTORY_LIMIT = 64
STORE_LIMIT = 256
FILE_OPEN = re.compile(r"File opened:(.*) Size:([0-9]+)")
WORK_START = re.compile(rb"Starting SD card print \(position ([0-9]+)\)")
WORK_EXIT = re.compile(rb"Exiting SD card print \(position ([0-9]+)\)")
WORK_EOF = b"Finished SD card print"
LOG_OVERLAP = 512


class JobIdentityError(ValueError):
    """The exact execution could not be established."""


class AwaitingStatus(RuntimeError):
    """Separate provider reads have not converged for the same identity."""


def _uid(value):
    if not isinstance(value, str) or not JOB_UID.fullmatch(value) or int(value, 16) == 0:
        raise JobIdentityError("Invalid Moonraker job ID.")
    return int(value, 16)


def _positive(value):
    return type(value) in (int, float) and 0 < value < math.inf


def _jobs(response):
    if not isinstance(response, dict):
        raise JobIdentityError("Missing Moonraker history response.")
    rows = response.get("jobs")
    if not isinstance(rows, list) or type(response.get("count")) is not int:
        raise JobIdentityError("Invalid Moonraker history response.")
    if response["count"] != len(rows) or len(rows) > HISTORY_LIMIT:
        raise JobIdentityError("Moonraker history does not fit the requested window.")
    numbered = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("filename"), str):
            raise JobIdentityError("Invalid Moonraker history row.")
        number = _uid(row.get("job_id"))
        if numbered and numbered[-1][0] <= number:
            raise JobIdentityError("Moonraker history is duplicated or out of order.")
        numbered.append((number, row))
    return numbered


def _store(response):
    rows = response.get("gcode_store") if isinstance(response, dict) else None
    if not isinstance(rows, list) or not 0 < len(rows) <= STORE_LIMIT:
        raise JobIdentityError("Moonraker's file-open witness buffer is unavailable.")
    last = 0
    messages = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("message"), str) or (
            row.get("type") not in ("command", "response")
        ) or not _positive(row.get("time")) or row["time"] < last:
            raise JobIdentityError("Moonraker's file-open witness buffer is malformed.")
        last = row["time"]
        canonical = json.dumps([last, row["type"], row["message"]], separators=(",", ":"), ensure_ascii=True)
        messages.append((sha256(canonical.encode("ascii")).hexdigest(), row))
    return messages


@dataclass(frozen=True)
class OpenWitness:
    """Detect repeated successful opens even if history missed a state transition."""

    anchor: str
    opens: int = 0
    selected: bool = False
    done: bool = False

    @classmethod
    def before_upload(cls, response):
        return cls(_store(response)[-1][0])

    def advance(self, name, size, response):
        rows = _store(response)
        anchors = [index for index, (tag, _) in enumerate(rows) if tag == self.anchor]
        if len(anchors) != 1:
            raise JobIdentityError("Moonraker's file-open witness was interrupted.")
        opens, selected, done = self.opens, self.selected, self.done
        for _, row in rows[anchors[0] + 1:]:
            if row["type"] != "response":
                continue
            message = row["message"]
            match = FILE_OPEN.fullmatch(message)
            if match:
                if match[1] != name or int(match[2]) != size:
                    raise JobIdentityError("Klipper opened a different filename or size from the qualified file.")
                opens += 1
            elif message == "File selected":
                if opens != 1 or selected:
                    raise JobIdentityError("Klipper reported an unbound file selection.")
                selected = True
            elif message == "Done printing file":
                if not selected or done:
                    raise JobIdentityError("Klipper reported an unbound file completion.")
                done = True
        if opens > 1:
            raise JobIdentityError("Klipper opened the same qualified file more than once.")
        return OpenWitness(rows[-1][0], opens, selected, done)


@dataclass(frozen=True)
class WorkWitness:
    """Also reject a rewind/resume that did not reopen the G-code file."""

    offset: int
    overlap: int
    anchor: str
    starts: int = 0
    finished: bool = False
    exit_position: int | None = None

    @classmethod
    def before_upload(cls, start, data):
        end = data.rfind(b"\n") + 1
        if end < LOG_OVERLAP:
            raise JobIdentityError("Klipper's work log has no complete overlap window.")
        anchor = sha256(data[end - LOG_OVERLAP:end]).hexdigest()
        return cls(start + end, LOG_OVERLAP, anchor)

    def advance(self, start, data):
        if start != self.offset - self.overlap or len(data) < self.overlap or (
            sha256(data[:self.overlap]).hexdigest() != self.anchor
        ):
            raise JobIdentityError("Klipper's work log was interrupted or rotated.")
        end = data.rfind(b"\n") + 1
        starts, finished, exit_position = self.starts, self.finished, self.exit_position
        for line in data[self.overlap:end].splitlines():
            match = WORK_START.fullmatch(line)
            if match:
                if starts or match[1] != b"0":
                    raise JobIdentityError("Klipper logged a second or noninitial SD-card execution.")
                starts += 1
            if line == WORK_EOF:
                if not starts or finished:
                    raise JobIdentityError("Klipper logged completion without one fresh SD-card execution.")
                finished = True
            exit_row = WORK_EXIT.fullmatch(line)
            if exit_row:
                if not finished or exit_position is not None:
                    raise JobIdentityError("Klipper's worker exited before the single uninterrupted completion.")
                exit_position = int(exit_row[1])
        anchor = sha256(data[end - self.overlap:end]).hexdigest()
        return WorkWitness(start + end, self.overlap, anchor, starts, finished, exit_position)


@dataclass(frozen=True)
class QualifiedFile:
    name: str
    digest: str
    size: int
    metadata_uuid: str
    uploaded_at: float
    history_floor: int

    def check_file(self, metadata, content=None):
        if (
            metadata.get("filename") != self.name
            or metadata.get("size") != self.size
            or metadata.get("uuid") != self.metadata_uuid
            or metadata.get("modified") != self.uploaded_at
        ):
            raise JobIdentityError("The uploaded file's Moonraker metadata changed.")
        if content is not None and (
            len(content) != self.size or sha256(content).hexdigest() != self.digest
        ):
            raise JobIdentityError("The uploaded G-code bytes changed.")

    def _job(self, history):
        rows = _jobs(history)
        if self.history_floor and not any(number == self.history_floor for number, _ in rows):
            raise JobIdentityError("The pre-Start history boundary is missing.")
        if not self.history_floor and len(rows) == HISTORY_LIMIT:
            raise JobIdentityError("The initial history changed beyond the observation window.")
        candidates = [row for number, row in rows if row["filename"] == self.name]
        if len(candidates) > 1:
            raise JobIdentityError("Moonraker recorded multiple executions of the same file.")
        if not candidates:
            return None
        row = candidates[0]
        if _uid(row["job_id"]) <= self.history_floor:
            raise JobIdentityError("The execution predates the pre-Start history boundary.")
        start_time = row.get("start_time")
        if not _positive(start_time) or start_time < self.uploaded_at:
            raise JobIdentityError("The execution predates the qualified upload.")
        metadata = row.get("metadata")
        if (
            row.get("exists") is not True
            or not isinstance(metadata, dict)
            or metadata.get("uuid") != self.metadata_uuid
            or metadata.get("size") != self.size
            or metadata.get("modified") != self.uploaded_at
        ):
            raise JobIdentityError("Execution history does not identify the qualified file.")
        return row

    def observe_start(self, history, print_stats, metadata):
        """Only record a start while Klipper and Moonraker both show it running."""
        self.check_file(metadata)
        row = self._job(history)
        if row is None:
            if print_stats.get("state") in ACTIVE_STATES and print_stats.get("filename") == self.name:
                raise AwaitingStatus("Waiting for Moonraker to record the matching physical Start.")
            return None
        active = print_stats.get("state") in ACTIVE_STATES and print_stats.get("filename") == self.name
        if row.get("status") == "completed" and active:
            raise AwaitingStatus("Waiting for Klipper and Moonraker to agree that the observed execution ended.")
        if row.get("status") == "in_progress" and print_stats.get("state") in IDLE_STATES:
            raise AwaitingStatus("Waiting for Klipper to report the recorded physical Start.")
        if (
            row.get("status") != "in_progress"
            or not active
        ):
            raise JobIdentityError("The calibrated file was not observed running.")
        if metadata.get("job_id") is None:
            raise AwaitingStatus("Waiting for the observed Start's Moonraker metadata UID.")
        if metadata["job_id"] != row["job_id"]:
            raise JobIdentityError("Live Moonraker file metadata names a different execution.")
        return row["job_id"]

    def confirm_completion(self, started_uid, history, direct_job, print_stats, metadata, content):
        """Check independent list and UID lookup before returning an owner result."""
        self.check_file(metadata, content)
        row = self._job(history)
        if row is None or row["job_id"] != started_uid or metadata.get("job_id") != started_uid:
            raise JobIdentityError("Completion does not match the observed execution.")
        if (row.get("status") == "in_progress" and print_stats.get("state") == "complete"
                and print_stats.get("filename") == self.name):
            raise AwaitingStatus("Waiting for the observed execution's history entry to finish.")
        compared = ("job_id", "filename", "status", "start_time", "end_time", "print_duration", "metadata")
        if not isinstance(direct_job, dict) or any(direct_job.get(k) != row.get(k) for k in compared):
            raise JobIdentityError("Independent Moonraker history reads disagree.")
        if (
            row.get("status") != "completed"
            or not _positive(row.get("end_time"))
            or row["end_time"] < row["start_time"]
            or not _positive(row.get("print_duration"))
            or print_stats.get("state") != "complete"
            or print_stats.get("filename") != self.name
            or not _positive(print_stats.get("print_duration"))
        ):
            raise JobIdentityError("The observed execution did not complete successfully.")
        return started_uid


def qualify_file(name, digest, size, content, metadata, history):
    match = FILE_SUFFIX.fullmatch(name) if isinstance(name, str) else None
    if not match or match[1] != digest or type(size) is not int or not 0 < size <= MAX_FILE_SIZE:
        raise JobIdentityError("Invalid Phase 3 artifact identity.")
    uuid = metadata.get("uuid")
    try:
        if str(UUID(uuid)) != uuid:
            raise ValueError()
    except (AttributeError, TypeError, ValueError):
        raise JobIdentityError("Moonraker did not assign a file metadata UUID.") from None
    uploaded_at = metadata.get("modified")
    if not _positive(uploaded_at) or metadata.get("job_id") is not None:
        raise JobIdentityError("Uploaded file has prior execution metadata or no timestamp.")
    rows = _jobs(history)
    if any(row["filename"] == name or row.get("status") == "in_progress" for _, row in rows):
        raise JobIdentityError("Moonraker already recorded this filename or an active print.")
    floor = rows[0][0] if rows else 0
    artifact = QualifiedFile(name, digest, size, uuid, uploaded_at, floor)
    artifact.check_file(metadata, content)
    return artifact

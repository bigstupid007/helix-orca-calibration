#!/usr/bin/env python3
"""Bridge one qualified Voron Temperature job. The owner uses stock Helix Print."""

from argparse import ArgumentParser
from base64 import b64encode
from dataclasses import asdict
import fcntl
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from integration.phase3.history import (
    AwaitingStatus, FILE_SUFFIX, MAX_FILE_SIZE, JobIdentityError, OpenWitness, QualifiedFile, WorkWitness,
    qualify_file,
)
from integration.phase3.moonraker import IDLE, SCHEMA, MoonrakerError, PrinterBusy, Voron


STATE = Path.home() / ".local/state/helix-orca-calibration/phase3"
ARTIFACT_FIELDS = ("file", "digest", "bytes", "metadata_uuid", "modified")
SCREENS = ("requested", "verified", "ready", "printing", "complete", "chosen", "done", "failed")


def load(path):
    with path.open("rb") as stream:
        data = stream.read(256 * 1024 + 1)
    if len(data) > 256 * 1024:
        raise ValueError(f"Oversized {path.name}.")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError(f"Invalid {path.name}.")
    return value


def save(path, value):
    temporary = path.with_suffix(".pending")
    with temporary.open("w", encoding="ascii") as stream:
        json.dump(value, stream, ensure_ascii=True, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def ps(value):
    return "'" + str(value).replace("'", "''") + "'"


class Run:
    def __init__(self, path):
        self.path = path
        self.authority = load(path / "authority.json")
        raw = json.dumps(self.authority, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii")
        self.authority_sha256 = sha256(raw).hexdigest()
        session = self.authority["session"]
        start, end = self.authority["start"], self.authority["end"]
        if (self.authority["schema"] != SCHEMA or not re.fullmatch(r"[0-9a-f]{32}", session)
                or any(type(v) is not int or v % 5 for v in (start, end))
                or not 150 <= end < start <= 300 or not 5 <= start - end <= 30):
            raise ValueError("Invalid Phase 3 authority.")
        self.request = {
            "schema": SCHEMA, "session": session, "job": session + "-1", "sequence": 1,
            "start": start, "end": end,
        }
        self.profile = self.authority["profiles"]["filament"]
        self.current = self.authority["current"]
        self.spool = self.authority["active_spool"]
        self.config_sha256 = self.authority["printer_config_sha256"]
        if (not self.profile.startswith("Phase 3 ") or not re.fullmatch(r"\d{3}", self.current)
                or type(self.spool) is not int or self.spool <= 0
                or not re.fullmatch(r"[0-9a-f]{64}", self.config_sha256)):
            raise ValueError("Missing qualified disposable filament context.")
        self.voron = Voron(self.authority["lan_address"], self.authority["hostname"], self.authority["moonraker"])
        self.journal = path / "journal.json"
        self.state = load(self.journal) if self.journal.exists() else {}
        self.unsettled_since = None
        if self.state and (
            not self.same_job(self.state) or self.state.get("authority_sha256") != self.authority_sha256
        ):
            raise ValueError("The existing journal belongs to another session.")

    def same_job(self, record):
        return isinstance(record, dict) and all(record.get(k) == v for k, v in self.request.items())

    def record(self, **fields):
        self.state = {**self.request, "authority_sha256": self.authority_sha256, **self.state, **fields}
        save(self.journal, self.state)

    def spare(self, screen=None, export=""):
        source = (ROOT / "scripts/spare-phase3-mailbox.ps1").read_text()
        encoded = ""
        if screen is not None:
            data = json.dumps(screen, ensure_ascii=True, separators=(",", ":")).encode("ascii")
            if len(data) > 2500:
                raise ValueError("The Phase 3 screen receipt is too large.")
            encoded = b64encode(data).decode("ascii")
        command = (f"& {{\n{source}\n}} -Run {ps(self.path)} -Session {ps(self.request['session'])}"
                   f" -Screen {ps(encoded)} -Export {ps(export)}")
        spec = spec_from_file_location("spare_access", ROOT / "scripts/spare-access.py")
        access = module_from_spec(spec)
        spec.loader.exec_module(access)
        result = access.request("exec", command, timeout=50)
        if result.get("exit_code") != 0 or result.get("error") or result.get("output_truncated"):
            raise RuntimeError("The isolated Spare worker did not complete the mailbox operation.")
        return json.loads(result["stdout"])

    def event(self, phase, **fields):
        artifact = self.state.get("artifact", {})
        payload = {**self.request, "phase": phase, "preset": self.profile, "current": self.current,
                   **artifact, **fields}
        self.voron.event(payload)

    def prepare(self, screen):
        if not screen:
            self.spare()
            self.voron.status(idle=True)
            self.check_spool()
            self.event("offer")
            return "Waiting for the owner to prepare the tower on HelixScreen."
        if not self.same_job(screen) or screen.get("phase") != "requested":
            raise ValueError("The live screen does not identify this preparation.")
        response = self.spare(screen)["record"]
        if response is None or response.get("phase") == "preparing":
            return "Waiting for native Orca generation and restoration."
        if not self.same_job(response):
            raise ValueError("Orca replied for a different preparation.")
        if response["phase"] in ("failed", "refused", "uncertain"):
            return self.block("Orca could not complete native preparation.")
        export = "phase3-" + self.request["job"] + ".gcode"
        basename = "phase3-" + self.request["job"] + "-" + response.get("digest", "") + ".gcode"
        if (response["phase"] != "ready" or response.get("file") != basename or not FILE_SUFFIX.fullmatch(basename)
                or response.get("export") != export or response.get("preset") != self.profile
                or response.get("current") != self.current or response.get("printer") != self.authority["profiles"]["printer"]):
            raise ValueError("Orca did not identify the qualified native project and export.")
        path = self.path / "files" / export
        if not path.is_file():
            self.spare(export=export)
        self.check_local(path, response)
        self.record(phase="prepared", native=response, export=export)
        return "Native G-code retained locally. Physical preflight is required before upload."

    def check_local(self, path, receipt):
        with path.open("rb") as stream:
            contents = stream.read(MAX_FILE_SIZE + 1)
        if not contents.endswith(b"\n") or not 0 < len(contents) <= MAX_FILE_SIZE or len(contents) != receipt["bytes"] or (
            sha256(contents).hexdigest() != receipt["digest"]
        ):
            raise ValueError("The local native export differs from Orca's exact receipt.")
        return contents

    def publish(self):
        if self.state.get("phase") != "prepared":
            raise RuntimeError("A single completed native preparation must precede this upload.")
        proof = load(self.path / "preflight.json")
        native = self.state["native"]
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        dirty = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True)
        if (
            not self.same_job(proof) or proof.get("candidate") != commit or dirty
            or proof.get("authority_sha256") != self.authority_sha256
            or any(proof.get(k) != native[k] for k in ("file", "digest", "bytes"))
            or any(proof.get(key) is not True for key in (
                "astra_review_passed", "actual_profiles_verified", "native_direct_stock_route_verified",
                "material_and_machine_verified", "rollback_verified", "isolated_runtime_verified",
            ))
        ):
            raise RuntimeError("Exact-file Phase 3 preflight has not passed.")
        contents = self.check_local(self.path / "files" / self.state["export"], native)
        self.voron.status(idle=True)
        self.check_spool()
        if self.voron.config_sha256() != self.config_sha256:
            raise RuntimeError("The live Voron configuration differs from the reviewed snapshot.")
        witness = OpenWitness.before_upload(self.voron.gcode_responses())
        work = WorkWitness.before_upload(*self.voron.klippy_log())
        self.record(phase="upload_pending", open_witness=asdict(witness), work_witness=asdict(work))
        upload = self.voron.upload_only(native["file"], contents)
        self.voron.status(idle=True)
        witness = witness.advance(native["file"], native["bytes"], self.voron.gcode_responses())
        work = work.advance(*self.voron.klippy_log(work.offset - work.overlap))
        if witness.opens or work.starts:
            raise JobIdentityError("Klipper loaded the file before its exact pre-Start check.")
        metadata = self.voron.metadata(native["file"])
        file = qualify_file(native["file"], native["digest"], native["bytes"],
                            self.voron.file(native["file"]), metadata, self.voron.history())
        artifact = {**{key: native[key] for key in ("file", "digest", "bytes")},
                    "metadata_uuid": file.metadata_uuid, "modified": file.uploaded_at}
        self.record(phase="ready", fence=asdict(file), artifact=artifact, upload=upload,
                    open_witness=asdict(witness), work_witness=asdict(work))
        return "Exact upload-only artifact verified. The screen can show Ready."

    def block(self, message):
        self.record(phase="blocked", reason=message)
        self.event("failed", message=message)
        return message

    def check_spool(self):
        if self.voron.spool() != self.spool:
            raise JobIdentityError("The active Voron spool changed. Phase 3 is closed.")

    def acknowledge(self, response, uid, value):
        if not self.same_job(response) or response.get("phase") not in ("applied", "unchanged") or (
            response.get("history_job_id") != uid or response.get("value") != value
        ) or any(response.get(k) != self.state["artifact"][k] for k in ("file", "digest", "bytes")):
            raise JobIdentityError("The native Orca acknowledgment does not identify the owner selection.")
        self.event("applied", history_job_id=uid, value=value, live=response.get("live"),
                   unchanged=response["phase"] == "unchanged")

    def reconcile(self):
        if self.state.get("phase") != "done":
            raise RuntimeError("Only a completed return can be reconciled.")
        response = self.spare()["record"]
        self.acknowledge(response, self.state["completion_uid"], self.state["value"])
        return "Rechecked the previously delivered edit without applying a result."

    def observe(self, screen):
        file = QualifiedFile(**self.state["fence"])
        stats = self.voron.status()
        self.check_spool()
        if stats["state"] in ("printing", "paused") and stats["filename"] != file.name:
            return self.block("A different physical job is active. Phase 3 is closed.")
        history = self.voron.history()
        metadata = self.voron.metadata(file.name)
        recorded_witness = OpenWitness(**self.state["open_witness"])
        witness = recorded_witness.advance(file.name, file.size, self.voron.gcode_responses())
        if witness != recorded_witness:
            self.record(open_witness=asdict(witness))
        recorded_work = WorkWitness(**self.state["work_witness"])
        work = recorded_work.advance(*self.voron.klippy_log(recorded_work.offset - recorded_work.overlap))
        if work != recorded_work:
            self.record(work_witness=asdict(work))
        started = self.state.get("started")
        exact_screen = self.same_job(screen) and all(
            screen.get(k) == self.state["artifact"][k] for k in ARTIFACT_FIELDS
        )
        if not self.state.get("screen_ready"):
            if stats["state"] not in IDLE or metadata.get("job_id") is not None or witness.opens or work.starts:
                raise JobIdentityError("A physical Start was seen before the screen's Ready receipt.")
            if exact_screen and screen["phase"] == "verified":
                self.record(screen_ready=True)
        if self.state.get("screen_ready") and not self.state.get("owner_ready_seen"):
            if exact_screen and screen["phase"] == "ready":
                self.record(owner_ready_seen=True)
            elif stats["state"] not in IDLE or metadata.get("job_id") is not None or witness.opens or work.starts:
                raise AwaitingStatus("Waiting for the owner's Ready screen receipt after the observed Start.")
        if not started or stats["state"] in ("printing", "paused"):
            observed = file.observe_start(history, stats, metadata)
            if started and observed != started:
                if observed is None and metadata.get("job_id") is None:
                    raise AwaitingStatus("Waiting for the known execution's metadata link.")
                raise JobIdentityError("The running execution no longer matches the observed job.")
            if observed:
                if not self.state.get("owner_ready_seen"):
                    raise JobIdentityError("Moonraker has no confirmed owner-visible Ready receipt.")
                if witness.opens != 1 or not witness.selected or work.starts != 1:
                    raise AwaitingStatus("Start is observed. Waiting for its independent Klipper receipts.")
                self.record(phase="printing", started=observed)
                self.event("printing", history_job_id=observed)
                return "The exact physical execution has a new Moonraker history ID."
            if stats["state"] in IDLE:
                try:
                    self.voron.status(idle=True)
                except PrinterBusy as busy:
                    raise AwaitingStatus("The printer state changed while rechecking Ready.") from busy
                self.event("ready", owner_ready=self.state.get("screen_ready") is True)
            return "Waiting for the owner's stock HelixScreen Print action."
        uid = file.confirm_completion(started, history, self.voron.job(started), stats, metadata,
                                      self.voron.file(file.name))
        if witness.opens != 1 or work.starts != 1:
            raise JobIdentityError("Klipper did not confirm one open and one execution.")
        if not witness.done or not work.finished or work.exit_position is None:
            raise AwaitingStatus("Waiting for the same SD-card execution's finish receipt.")
        if work.exit_position != file.size:
            raise JobIdentityError("Klipper's terminal byte position differs from the qualified artifact.")
        if not exact_screen:
            raise JobIdentityError("Helix and Moonraker disagree on the completed artifact.")
        if screen.get("history_job_id") not in (None, uid):
            raise JobIdentityError("Helix recorded a different physical execution.")
        if screen["phase"] in ("ready", "printing", "complete"):
            self.record(phase="complete", completion_uid=uid)
            self.event("complete", history_job_id=uid, history_verified=True)
            return "The same physical job completed. Waiting for the owner's temperature choice."
        if screen["phase"] not in ("chosen", "done"):
            raise JobIdentityError("Helix no longer permits a return for this Temperature run.")
        if (screen.get("history_job_id") != uid or screen.get("history_verified") is not True
                or screen.get("completion") != file.name or type(screen.get("value")) is not int
                or screen["value"] not in range(self.request["end"], self.request["start"] + 1, 5)):
            raise JobIdentityError("The choice does not match the verified physical completion.")
        previous_value = self.state.get("value")
        if previous_value is not None and previous_value != screen["value"]:
            raise JobIdentityError("Helix replaced the original owner selection.")
        self.record(phase="returning", completion_uid=uid, value=screen["value"])
        response = self.spare(screen if screen["phase"] == "chosen" else None)["record"]
        if not self.same_job(response):
            raise JobIdentityError("Orca no longer identifies the exact prepared job.")
        phase = response["phase"]
        if phase in ("failed", "refused", "uncertain"):
            return self.block(str(response.get("message", "Orca refused the exact result."))[:250])
        if phase in ("applied", "unchanged"):
            self.acknowledge(response, uid, screen["value"])
            if screen["phase"] == "done":
                self.record(phase="done", final=response, live_unsaved_confirmed=response.get("live") is True)
            return "Verified native Orca acknowledgment."
        return "The verified choice is pending at the originating Orca preset."

    def tick(self):
        phase = self.state.get("phase")
        if phase == "blocked":
            return self.state["reason"]
        if phase == "done":
            return "The single Phase 3 authorization is consumed."
        if phase == "upload_pending":
            return "The upload outcome is uncertain. Do not repeat the physical test."
        if phase == "prepared":
            return "Waiting for exact-file preflight before upload."
        screen = self.voron.screen()
        if screen is not None and (not self.same_job(screen) or screen.get("phase") not in SCREENS):
            raise JobIdentityError("The retained native screen state belongs to a different job.")
        if phase is None:
            return self.prepare(screen)
        try:
            message = self.observe(screen)
        except AwaitingStatus as pending:
            now = time.monotonic()
            if self.unsettled_since is None:
                self.unsettled_since = now
            if now - self.unsettled_since > 20:
                return self.block("The exact execution's read-only completion receipts did not converge.")
            return str(pending)
        except JobIdentityError as error:
            return self.block(str(error))
        self.unsettled_since = None
        return message


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("watch", "publish", "reconcile"))
    parser.add_argument("--run", default="voron")
    parser.add_argument("--seconds", type=int, default=120)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,24}", args.run) or not 1 <= args.seconds <= 3600:
        parser.error("Use a bounded Phase 3 run name and duration.")
    os.umask(0o077)
    path = STATE / args.run
    with (path / "owner.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run = Run(path)
        if args.operation == "publish":
            print(run.publish(), flush=True)
            return
        if args.operation == "reconcile":
            print(run.reconcile(), flush=True)
            return
        deadline = time.monotonic() + args.seconds
        previous = None
        while time.monotonic() < deadline:
            message = run.tick()
            if message != previous:
                print(message, flush=True)
                previous = message
            if run.state.get("phase") in ("prepared", "done", "blocked", "upload_pending"):
                return
            time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except (JobIdentityError, MoonrakerError, OSError, RuntimeError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)

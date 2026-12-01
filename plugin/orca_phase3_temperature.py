# SPDX-License-Identifier: GPL-3.0-or-later
# /// script
# requires-python = ">=3.12"
#
# [tool.orcaslicer.plugin]
# id = "helix-orca-phase3-temperature"
# name = "Temperature Round Trip (Voron)"
# description = "Prepare native Temperature towers and return results in the isolated Phase 3 nightly."
# author = "Helix-Orca Calibration"
# version = "0.1.0"
# type = "script"
# ///
"""Native Phase 3 Temperature capability for isolated copies of the Voron presets."""

import csv
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
from queue import Empty, SimpleQueue
import re

import orca

SCHEMA = "helix-orca-temperature/v3"
DATA_SUFFIX = ("HelixOrcaCalibration", "phase3-2aeb1488", "data")
ORCA_APP_VERSION = "02.08.01.55"
ORIGIN_SLOT = 1
DISPOSABLE_PREFIX = "Phase 3 "
RESULT_KEY = "nozzle_temperature"
FIRST_LAYER_KEY = "nozzle_temperature_initial_layer"
SETTINGS = (
    ("filament", {"filament_slot": ORIGIN_SLOT}),
    ("process", {}),
    ("printer", {}),
)
# The same pinned native generation APIs and target-bound restore from Phase 2.
TEMPORARY = {
    "filament": {RESULT_KEY, FIRST_LAYER_KEY},
    "process": {"enable_wrapping_detection", "initial_layer_print_height"},
    "printer": {"resonance_avoidance"},
}
MAX_RECORD = 256 * 1024
MAX_GCODE = 8 * 1024 * 1024

PAGE = """
<style>body{margin:12px;font:14px system-ui}p{overflow-wrap:anywhere}</style>
<p>Temperature · Voron</p>
<p id="status" role="status">Checking this isolated Orca session…</p>
<script>orca.onMessage(({status}) => document.getElementById('status').textContent = status);</script>
"""


def read_record(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_RECORD + 1)
    if len(data) > MAX_RECORD:
        raise ValueError("The Phase 3 record exceeds its size limit.")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("Expected a Phase 3 record.")
    return value


def write_record(path, record):
    data = json.dumps(record, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    if len(data) > MAX_RECORD:
        raise ValueError("The Phase 3 record exceeds its size limit.")
    temporary = path.with_suffix(".pending")
    with temporary.open("w", encoding="ascii") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def validate_message(message, authority):
    """Return the sequence only for this run and a supported Temperature range."""
    session = authority["session"]
    sequence = message.get("sequence")
    start, end = message.get("start"), message.get("end")
    if (
        message.get("schema") != SCHEMA or message.get("session") != session
        or type(sequence) is not int or sequence != 1
        or message.get("job") != f"{session}-{sequence}"
        or type(start) is not int or type(end) is not int
        or not 150 <= end < start <= 300 or start % 5 or end % 5 or start - end > 30
        or (start, end) != (authority["start"], authority["end"])
    ):
        raise ValueError("Temperature message is outside this authorized Voron run.")
    return sequence


def same_artifact(message, ready):
    return all(message.get(key) == ready[key] for key in ("digest", "file", "bytes"))


def temperature_variant(snapshot):
    filament = snapshot["edited"]["filament"]
    value = filament.get(RESULT_KEY)
    if not isinstance(value, str):
        raise RuntimeError("The native filament temperature vector is unavailable.")
    temperatures = value.split(",")
    if any(not re.fullmatch(r"[0-9]{2,3}", value) for value in temperatures):
        raise RuntimeError("The native filament temperature vector is unavailable.")
    if len(temperatures) == 1:
        return temperatures, 0
    printer = snapshot["edited"]["printer"]
    try:
        variants = next(csv.reader([filament["filament_extruder_variant"]], delimiter=";", strict=True))
        active = next(csv.reader([printer["printer_extruder_variant"]], delimiter=";", strict=True))
    except (csv.Error, KeyError) as error:
        raise RuntimeError("The native printer and filament variant names are unavailable.") from error
    if len(active) != 1 or len(variants) != len(temperatures) or variants.count(active[0]) != 1:
        raise RuntimeError("The originating printer variant did not identify one filament temperature.")
    return temperatures, variants.index(active[0])


def material_limit(snapshot, key, count, index):
    value = snapshot["edited"]["filament"].get(key)
    if not isinstance(value, str):
        raise RuntimeError("The disposable filament temperature range is unavailable.")
    values = value.split(",")
    if len(values) not in (1, count) or not all(re.fullmatch(r"[0-9]{2,3}", v) for v in values):
        raise RuntimeError("The disposable filament temperature range is unavailable.")
    return int(values[index] if len(values) > 1 else values[0])


class RoundTrip:
    def __init__(self, is_closed=lambda: False):
        self.is_closed = is_closed
        self.data = self.isolated()
        self.fixture = self.data / "phase3-test" / "origin.3mf"
        self.storage = Path(orca.host.plugin.storage())
        if PureWindowsPath(self.data) not in PureWindowsPath(self.storage).parents:
            raise RuntimeError("Orca returned storage outside the Phase 3 data directory.")
        binding = read_record(self.storage / "authority.json")
        self.authority = binding
        self.session = binding.get("session", "")
        start, end = binding.get("start"), binding.get("end")
        if (binding.get("schema") != SCHEMA or not isinstance(self.session, str)
                or not re.fullmatch(r"[0-9a-f]{32}", self.session)
                or type(start) is not int or type(end) is not int
                or not 150 <= end < start <= 300 or start % 5 or end % 5 or start - end > 30):
            raise ValueError("The isolated mailboxes have no matching run identity.")
        profiles = binding.get("profiles")
        if (not isinstance(profiles, dict) or set(profiles) != {kind for kind, _ in SETTINGS}
                or any(not isinstance(name, str) or not name.startswith(DISPOSABLE_PREFIX) for name in profiles.values())):
            raise ValueError("Phase 3 requires the named disposable Voron presets.")
        self.profiles = profiles
        try:
            self.journal = read_record(self.storage / "journal.json")
            validate_message(self.journal, self.authority)
        except FileNotFoundError:
            self.journal = None

    def call(self, command, **arguments):
        if self.is_closed():
            raise RuntimeError("The Temperature panel closed.")
        result = orca.host.tools.call(command, arguments)
        for _ in range(4):
            if result.get("status") != "running":
                break
            result = orca.host.tools.call("app_wait", {
                "for": "job", "job": result["job"], "timeout_s": 30,
            })
        if result.get("status") in ("running", "blocked_by_dialog"):
            raise RuntimeError(f"Orca did not finish {command}.")
        return result

    def isolated(self):
        data = Path(os.environ.get("LOCALAPPDATA", ""), *DATA_SUFFIX)
        state = self.call("app_state")
        if (
            state["platform"] != "windows"
            or state["version"] != ORCA_APP_VERSION
            or not PureWindowsPath(data).is_absolute()
            or PureWindowsPath(state["config_folder"]) != PureWindowsPath(data)
            or state["printer_technology"] != "FFF"
            or state["network_plugin"]["loaded"] is not False
            or state["account"]["signed_in"] is not False
            or state["account"]["bambu_signed_in"] is not False
            or state["mcp"]["serving"] is not False
        ):
            raise RuntimeError("Open the isolated, signed-out Phase 3 Windows nightly.")
        return data

    def slots(self):
        rows = self.call("filament_list")["filaments"]
        return {
            str(row["filament_slot"]): row["preset"] if row["mixed"] is False else None
            for row in rows
        }

    def target(self):
        name = self.slots().get(str(ORIGIN_SLOT))
        if name != self.profiles["filament"]:
            raise RuntimeError("Slot 1 no longer contains the originating disposable Voron preset.")
        entries = self.call("preset_list", type="filament", source="user", query=name)["items"]
        if not any(row["name"] == name and row["user"] is True for row in entries):
            raise RuntimeError("Orca did not identify a disposable user preset.")
        return name

    def settings(self, kind, **target):
        result = self.call("settings_list", type=kind, include_meta=False, **target)
        items = result["items"]
        if not items or result["total"] != len(items) or result["offset"] != 0:
            raise RuntimeError(f"Orca did not return all {kind} settings.")
        values = {}
        for item in items:
            key, value = item["key"], item["value"]
            if key in values and values[key] != value:
                raise RuntimeError(f"Orca returned conflicting values for {kind} setting {key}.")
            values[key] = value
        return values

    def objects(self):
        return self.call("object_list")

    def tower(self):
        listing = self.objects()
        plates = listing["plates"]
        if len(plates) == 1 and plates[0]["index"] == 0 and not listing["outside"]:
            objects = plates[0]["objects"]
            if len(objects) == 1 and objects[0]["filament"] == ORIGIN_SLOT:
                return objects[0]
        raise RuntimeError("Orca did not retain the one originating Temperature tower.")

    def snapshot(self, require_fixture=True):
        state = self.call("app_state")
        if require_fixture and PureWindowsPath(state["project"]["path"]) != PureWindowsPath(self.fixture):
            raise RuntimeError("Open the isolated Phase 3 origin project in Orca.")
        name = self.target()
        names = {**state["presets"], "filament": name}
        selected = {kind: names[kind] for kind, _ in SETTINGS}
        if selected != self.profiles:
            raise RuntimeError("Select the qualified disposable Voron printer, process and filament presets.")
        return {
            "names": selected,
            "edited": {kind: self.settings(kind, **scope) for kind, scope in SETTINGS},
            "saved": {kind: self.settings(kind, preset=names[kind]) for kind, _ in SETTINGS},
        }

    def active_filament(self):
        reply = self.call("preset_list", type="filament", include_incompatible=True, limit=500)
        return next((row["name"] for row in reply["items"] if row.get("selected") is True), None)

    def record(self, **fields):
        journal = {**self.journal, **fields}
        write_record(self.storage / "journal.json", journal)
        self.journal = journal

    def publish(self, **fields):
        public = {key: value for key, value in self.journal.items() if key not in ("origin", "origin_slots")}
        public.update(fields)
        path = self.storage / "orca.json"
        try:
            if read_record(path) == public:
                return public["message"]
        except FileNotFoundError:
            pass
        write_record(path, public)
        return public["message"]

    def generate(self, request):
        self.isolated()
        initial = self.snapshot()
        original_slots = self.slots()
        app = self.call("app_state")
        # Orca adds the project's nozzle flow type to the edited printer
        # inventory only. Keep it in the original snapshot and restoration
        # checks; it is not an unsaved change to the printer preset.
        edited_presets = dict(initial["edited"])
        edited_presets["printer"] = {
            key: value for key, value in initial["edited"]["printer"].items()
            if key != "nozzle_volume_type"
        }
        if app["project"]["dirty"] is not False or edited_presets != initial["saved"]:
            raise RuntimeError("Use the clean disposable origin project and its saved fixture settings.")
        if initial["edited"]["process"].get("post_process") != "":
            raise RuntimeError("Use a process preset with no post-processing scripts.")
        if initial["edited"]["printer"].get("belt_printer") not in (None, "0"):
            raise RuntimeError("Use the non-belt disposable printer fixture.")
        preset = initial["names"]["filament"]
        if [slot for slot, selection in original_slots.items() if selection == preset] != [str(ORIGIN_SLOT)]:
            raise RuntimeError("The originating disposable preset must be assigned exclusively to slot 1.")
        temperatures, variant = temperature_variant(initial)
        start, end = request["start"], request["end"]
        low = material_limit(initial, "nozzle_temperature_range_low", len(temperatures), variant)
        high = material_limit(initial, "nozzle_temperature_range_high", len(temperatures), variant)
        if not low <= end < start <= high:
            raise RuntimeError("The requested tower exceeds the selected disposable filament's range.")
        self.record(origin=initial, origin_slots=original_slots)
        exported_path = self.storage / f"phase3-{request['job']}.gcode"
        generation = self.call(
            "calibration_generate_test", test="temperature", start=start, end=end,
            auto_scale=True, filament_slot=ORIGIN_SLOT,
        )
        tower = self.tower()
        identity = tower["id"]
        try:
            filament = generation["presets_changed"]["filament"]
            if (
                generation["test"] != "temperature" or generation["params"]["start"] != start
                or generation["params"]["end"] != end or filament["name"] != preset
                or filament["filament_slot"] != ORIGIN_SLOT or generation["names"] != [tower["name"]]
                or self.call("app_state")["project"]["name"] != generation["project"]
            ):
                raise RuntimeError("Orca generated a different calibration.")
            sliced = self.call("plate_slice", plates=0, timeout_s=120)
            plates = sliced["plates"]
            if (
                sliced["status"] != "done" or len(plates) != 1 or plates[0]["index"] != 0
                or plates[0]["outcome"] != "ok" or not plates[0].get("layers")
                or self.tower()["id"] != identity
            ):
                raise RuntimeError("Orca did not finish the matching native slice.")
            if self.settings("process").get("post_process") != "":
                raise RuntimeError("The process post-processing setting changed.")
            result = self.call("project_export", format="gcode", path=str(exported_path), plates=0)
            if result["export"] != "ok" or PureWindowsPath(result["path"]) != PureWindowsPath(exported_path):
                raise RuntimeError("Orca did not confirm the matching native export.")
        finally:
            self.restore_origin(initial, original_slots, generation, tower)

        with exported_path.open("rb") as stream:
            gcode = stream.read(MAX_GCODE + 1)
        if not gcode or len(gcode) > MAX_GCODE:
            raise RuntimeError("The Temperature export is empty or too large for Phase 3.")
        digest = hashlib.sha256(gcode).hexdigest()
        self.record(
            phase="ready", digest=digest, bytes=len(gcode), export=exported_path.name,
            file=f"phase3-{request['job']}-{digest}.gcode",
            preset=preset, printer=initial["names"]["printer"],
            current=temperatures[variant], layers=plates[0]["layers"],
            message=f"Native tower ready. Original settings restored for {preset}.",
        )

    def restore_origin(self, origin, original_slots, generation, tower):
        """Restore exactly the native changes recorded by the owned calibration."""
        state = self.call("app_state")
        if (
            state["project"]["name"] != generation["project"] or self.tower() != tower
            or self.active_filament() != origin["names"]["filament"]
            or self.slots() != original_slots
        ):
            raise RuntimeError("Orca context changed during preparation. Inspect the isolated project.")
        prepared = self.snapshot(require_fixture=False)
        if prepared["names"] != origin["names"] or prepared["saved"] != origin["saved"]:
            raise RuntimeError("The original saved presets changed during preparation.")
        changes = generation["presets_changed"]
        restore = {}
        for kind, scope in SETTINGS:
            before = origin["edited"][kind]
            current = prepared["edited"][kind]
            changed = {key: current.get(key) for key in before.keys() | current.keys()
                       if before.get(key) != current.get(key)}
            receipt = changes.get(kind, {}).get("changes", {})
            if changed != receipt or not changed.keys() <= TEMPORARY[kind]:
                raise RuntimeError(f"Unexpected {kind} edits in the calibration project. Inspect Orca.")
            restore[kind] = {key: before[key] for key in changed}
        for kind, scope in SETTINGS:
            if restore[kind]:
                self.restore_preset(kind, scope, origin, prepared, original_slots, restore[kind])
        if (
            self.snapshot(require_fixture=False) != origin or self.tower() != tower or self.slots() != original_slots
            or self.active_filament() != origin["names"]["filament"]
        ):
            raise RuntimeError("Orca did not confirm a clean generated project after restoration.")
        # The snapshot and native receipt rule out unrelated differences. The
        # only project being left here is the exact disposable generated tower.
        opened = self.call("project_open", path=str(self.fixture), discard_changes=True)
        if opened["opened"] != "project" or self.snapshot() != origin or self.slots() != original_slots:
            raise RuntimeError("Orca did not restore the original preset settings.")

    def restore_preset(self, kind, scope, origin, prepared, original_slots, values):
        editor = getattr(orca.host.preset, kind)
        target = origin["names"][kind]
        if self.is_closed():
            raise RuntimeError("Orca closed during native restoration.")
        transaction = editor.begin_update(slot_number=ORIGIN_SLOT) if kind == "filament" else editor.begin_update()
        if (
            transaction.target_name != target
            or (kind == "filament" and transaction.slot_number != ORIGIN_SLOT)
            or self.slots() != original_slots or self.settings(kind, **scope) != prepared["edited"][kind]
        ):
            raise RuntimeError(f"The {kind} target changed during native restoration.")
        for key, value in values.items():
            transaction.set(key, value)
        if self.is_closed():
            raise RuntimeError("Orca closed during native restoration.")
        result = transaction.commit()
        if (
            result.target_name != target or set(result.keys) != values.keys() or result.dirty is not False
            or (kind == "filament" and result.slot_assignment_changed)
        ):
            raise RuntimeError(f"Orca did not confirm the restored {kind} preset.")

    def apply(self, event):
        ready = self.journal
        value = event.get("value")
        uid = event.get("history_job_id")
        if (
            not same_artifact(event, ready) or event.get("completion") != ready["file"]
            or not isinstance(uid, str) or not re.fullmatch(r"[0-9A-F]{6,16}", uid) or int(uid, 16) == 0
            or event.get("history_verified") is not True
            or any(event.get(key) != ready[key] for key in ("start", "end"))
            or type(value) is not int or value not in range(ready["end"], ready["start"] + 1, 5)
        ):
            return "Ignored a result without the exact completed Temperature job."
        self.isolated()
        origin = ready["origin"]
        expected = origin["names"]["filament"]
        current_project = self.call("app_state")["project"]["path"]
        if PureWindowsPath(current_project) != PureWindowsPath(self.fixture):
            return "Waiting for the original isolated project. The result is held."
        if self.slots() != ready["origin_slots"] or self.target() != expected or self.snapshot() != origin:
            raise RuntimeError("The originating slot or preset settings changed. Result refused.")
        temperatures, variant = temperature_variant(origin)
        if str(value) == temperatures[variant]:
            self.record(phase="unchanged", value=value, history_job_id=uid,
                        message=f"{expected} already uses {value}°C.")
            return self.publish(live=False)

        transaction = orca.host.preset.filament.begin_update(slot_number=ORIGIN_SLOT)
        if (
            transaction.target_name != expected or transaction.slot_number != ORIGIN_SLOT
            or self.slots() != ready["origin_slots"] or self.snapshot() != origin
        ):
            raise RuntimeError("Orca bound a different or changed origin. Result refused.")
        temperatures[variant] = str(value)
        updated = ",".join(temperatures)
        transaction.set(RESULT_KEY, updated)
        self.record(phase="applying", value=value, history_job_id=uid, message="Checking the native edit.")
        if self.is_closed():
            raise RuntimeError("Orca closed before the edit could be confirmed.")
        result = transaction.commit()
        after = self.snapshot()
        edited = dict(origin["edited"]["filament"], **{RESULT_KEY: updated})
        if (
            result.target_name != expected or result.slot_number != ORIGIN_SLOT
            or list(result.keys) != [RESULT_KEY] or result.slot_assignment_changed
            or result.dirty is not True or list(result.shared_slots) != [ORIGIN_SLOT]
            or after != {**origin, "edited": {**origin["edited"], "filament": edited}}
        ):
            raise RuntimeError("Orca did not confirm the exact unsaved edit. Inspect the isolated preset.")
        self.record(phase="applied", shared_slots=list(result.shared_slots),
                    message=f"{expected} · {value}°C · modified and unsaved.")
        return self.publish(live=True)

    def tick(self):
        if self.journal and self.journal["phase"] in ("preparing", "applying"):
            self.record(phase="uncertain", message="Orca was interrupted. Inspect the isolated project before continuing this run.")
        try:
            screen = read_record(self.storage / "screen.json")
        except FileNotFoundError:
            return self.publish() if self.journal else "Waiting for a Temperature request from Helix."
        sequence = validate_message(screen, self.authority)
        previous = self.journal["sequence"] if self.journal else 0
        if sequence == previous + 1 and screen["phase"] == "requested":
            self.journal = {key: screen[key] for key in ("schema", "session", "sequence", "job", "start", "end")}
            self.record(phase="preparing", message="Orca is generating and slicing the native tower.")
            self.publish()
            try:
                self.generate(screen)
            except (orca.host.tools.ToolError, RuntimeError, OSError, ValueError) as error:
                self.record(phase="uncertain" if self.is_closed() else "failed", message=str(error))
        elif self.journal and sequence == previous:
            if (
                screen["phase"] == "interrupted" and self.journal["phase"] == "ready"
                and same_artifact(screen, self.journal)
            ):
                self.record(phase="failed", message="The physical run was interrupted. Start is closed.")
            elif screen["phase"] == "chosen" and self.journal["phase"] == "ready":
                try:
                    return self.apply(screen)
                except (orca.host.tools.ToolError, RuntimeError, ValueError) as error:
                    phase = "uncertain" if self.journal["phase"] == "applying" else "refused"
                    self.record(phase=phase, message=str(error))
        if self.journal and self.journal["phase"] == "applied":
            # Never replay a consumed result after cold restart. Its unsaved edit
            # disappears on discard/exit while the durable delivery receipt remains.
            return self.historical_status()
        if self.journal and self.journal["phase"] == "unchanged":
            return self.publish(live=False)
        return self.publish() if self.journal else "Waiting for a Temperature request from Helix."

    def historical_status(self):
        origin = self.journal["origin"]
        value = str(self.journal["value"])
        try:
            current = self.snapshot()
            original_values, variant = temperature_variant(origin)
            current_values, current_variant = temperature_variant(current)
            saved_values = current["saved"]["filament"][RESULT_KEY].split(",")
            if (
                current["names"]["filament"] != origin["names"]["filament"]
                or current_variant != variant
                or current["edited"].get("printer", {}).get("printer_extruder_variant")
                != origin["edited"].get("printer", {}).get("printer_extruder_variant")
                or current["edited"]["filament"].get("filament_extruder_variant")
                != origin["edited"]["filament"].get("filament_extruder_variant")
                or len(current_values) != len(original_values)
                or len(saved_values) != len(original_values)
                or saved_values[variant] not in (original_values[variant], value)
            ):
                raise RuntimeError("The originating context is no longer available.")
            saved, edited = saved_values[variant], current_values[variant]
        except (orca.host.tools.ToolError, RuntimeError, KeyError, csv.Error):
            return self.publish(live=None, message="Result already delivered. Current unsaved state is unavailable.")
        if edited != value or saved == value:
            return self.publish(live=False, message="Result already delivered. The unsaved edit is absent in this Orca session.")
        return self.publish(live=True)


class TemperatureRoundTrip(orca.script.ScriptPluginCapabilityBase):
    stop = None

    def get_name(self):
        return "Temperature Round Trip (Voron)"

    def execute(self):
        if self.stop is not None:
            return orca.ExecutionResult.success("The Voron Temperature panel is already open.")
        inbox = SimpleQueue()
        closed = False

        def stop():
            nonlocal closed
            if not closed:
                closed = True
                inbox.put(None)

        self.stop = stop
        panel = None
        try:
            panel = orca.host.ui.create_dock_panel(
                html=PAGE, title="Temperature Round Trip", width=335, height=230,
                on_close=self.stop,
            )
            try:
                proof = RoundTrip(lambda: closed)
            except (orca.host.tools.ToolError, OSError, RuntimeError, ValueError) as error:
                panel.post({"status": str(error)})
                inbox.get()
                return orca.ExecutionResult.success("Closed Voron Temperature panel.")
            previous = None
            while True:
                try:
                    inbox.get(timeout=0.75)
                    break
                except Empty:
                    try:
                        status = proof.tick()
                    except (orca.host.tools.ToolError, OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
                        status = f"Voron Temperature paused. {error}"
                    if status != previous and panel.is_open():
                        panel.post({"status": status})
                        previous = status
        finally:
            self.stop = None
            if panel is not None and panel.is_open():
                panel.close()
        return orca.ExecutionResult.success("Closed Voron Temperature panel.")

    def on_cancelled(self):
        if self.stop is not None:
            self.stop()

@orca.plugin
class Phase3TemperaturePlugin(orca.base):
    def register_capabilities(self):
        orca.request_permissions(tools=True)
        orca.register_capability(TemperatureRoundTrip)

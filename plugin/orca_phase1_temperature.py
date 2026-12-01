# /// script
# requires-python = ">=3.12"
#
# [tool.orcaslicer.plugin]
# id = "helix-orca-phase1-temperature"
# name = "Temperature API Proof"
# description = "Export a native Temperature tower and apply a simulated result in the isolated Phase 1 nightly."
# author = "Helix-Orca Calibration"
# version = "0.1.0"
# type = "script"
# ///
"""Offline, disposable-preset proof for the November 30 Orca Windows nightly."""

import os
from pathlib import PureWindowsPath
from queue import SimpleQueue
from time import time_ns

import orca


DATA_SUFFIX = ("HelixOrcaCalibration", "phase1-2aeb1488", "data")
DISPOSABLE_PRESETS = ("Phase 1 PLA A", "Phase 1 PLA B")
ORIGIN_SLOT = 1
RESULT_KEY = "nozzle_temperature"
RESULT_C = "220"

PAGE = """
<style>
  body { margin: 12px; font-size: 13px; }
  label, button { display: block; }
  button { margin: 6px 0 14px; width: 100%; text-align: left; }
  #status { overflow-wrap: anywhere; }
</style>
<p>Use a disposable PLA preset in filament slot 1.</p>
<label for="generate">Temperature tower · 225–215°C</label>
<button id="generate" type="button">Generate, Slice &amp; Export</button>
<label for="apply">Simulated nozzle temperature · 220°C</label>
<button id="apply" type="button" disabled>Apply to Originating Preset</button>
<p>Slots using the same preset share the edit.</p>
<p id="status" role="status"></p>
<script>
  const generate = document.getElementById('generate');
  const apply = document.getElementById('apply');
  const status = document.getElementById('status');
  function send(action, progress) {
    if (document.getElementById(action).disabled) return;
    generate.disabled = apply.disabled = true;
    status.textContent = progress;
    orca.postMessage({ action });
  }
  generate.onclick = () => send('generate', 'Generating and exporting the native tower…');
  apply.onclick = () => send('apply', 'Checking the originating preset…');
  orca.onMessage(message => {
    status.textContent = message.status;
    generate.disabled = false;
    apply.disabled = !message.canApply;
  });
</script>
"""


class Proof:
    def __init__(self, is_closed):
        self.is_closed = is_closed
        self.origin = None

    def require_open(self):
        if self.is_closed():
            raise RuntimeError("The proof panel was closed.")

    def call(self, name, **arguments):
        self.require_open()
        result = orca.host.tools.call(name, arguments)
        for _ in range(4):
            if result.get("status") != "running":
                break
            self.require_open()
            result = orca.host.tools.call(
                "app_wait", {"for": "job", "job": result["job"], "timeout_s": 30}
            )
        if result.get("status") in ("running", "blocked_by_dialog"):
            raise RuntimeError(f"Orca did not finish {name}. Check its current operation.")
        return result

    def isolated_data_dir(self):
        data = PureWindowsPath(os.environ.get("LOCALAPPDATA", ""), *DATA_SUFFIX)
        state = self.call("app_state")
        if (
            state["platform"] != "windows"
            or not data.is_absolute()
            or PureWindowsPath(state["config_folder"]) != data
        ):
            raise RuntimeError("Open the isolated Phase 1 Windows nightly to use this proof.")
        if (
            state["printer_technology"] != "FFF"
            or state["network_plugin"]["loaded"] is not False
            or state["account"]["signed_in"] is not False
            or state["account"]["bambu_signed_in"] is not False
            or state["mcp"]["serving"] is not False
        ):
            raise RuntimeError("Use the offline Phase 1 printer and signed-out Orca session.")
        return data

    def origin_slot_name(self):
        rows = self.call("filament_list")["filaments"]
        row = next((row for row in rows if row["filament_slot"] == ORIGIN_SLOT), None)
        return row.get("preset") if row and row["mixed"] is False else None

    def require_disposable(self, name):
        if name in DISPOSABLE_PRESETS:
            presets = self.call("preset_list", type="filament", source="user", query=name)["items"]
            if any(preset["name"] == name and preset["user"] is True for preset in presets):
                return
        raise RuntimeError("Assign Phase 1 PLA A or Phase 1 PLA B to slot 1.")

    def setting(self, key, preset_type, **target):
        result = self.call(
            "settings_get", type=preset_type, keys=[key], include_meta=False, **target
        )
        return next(item["value"] for item in result["items"] if item["key"] == key)

    def require_no_post_processing(self):
        if self.setting("post_process", "process") != "":
            raise RuntimeError("Use a process preset with no post-processing scripts.")

    def tower(self):
        listing = self.call("object_list")
        plates = listing["plates"]
        if len(plates) == 1 and plates[0]["index"] == 0 and not listing["outside"]:
            objects = plates[0]["objects"]
            if len(objects) == 1:
                tower = objects[0]
                if type(tower["id"]) is int and tower["filament"] == ORIGIN_SLOT:
                    return tower
        raise RuntimeError("The proof needs one native Temperature tower on the first plate.")

    def generate(self):
        self.origin = None
        data = self.isolated_data_dir()
        preset = self.origin_slot_name()
        self.require_disposable(preset)
        self.require_no_post_processing()
        storage = PureWindowsPath(orca.host.plugin.storage())
        if data not in storage.parents:
            raise RuntimeError("Orca returned storage outside the isolated data directory.")
        path = storage / f"temperature-225-215-{time_ns()}.gcode"

        generated = self.call(
            "calibration_generate_test", test="temperature", start=225, end=215,
            auto_scale=True, filament_slot=ORIGIN_SLOT,
        )
        filament = generated["presets_changed"]["filament"]
        if (
            generated["test"] != "temperature"
            or generated["params"]["start"] != 225
            or generated["params"]["end"] != 215
            or generated["params"]["auto_scale"] is not True
            or filament["filament_slot"] != ORIGIN_SLOT
            or filament["name"] != preset
            or self.origin_slot_name() != preset
        ):
            raise RuntimeError("Orca returned a different calibration or filament. Generate again.")
        tower = self.tower()
        if (
            generated["objects"] != 1
            or generated["plates"] != 1
            or generated["names"] != [tower["name"]]
            or self.call("app_state")["project"]["name"] != generated["project"]
        ):
            raise RuntimeError("The current model does not match the generation receipt.")
        tower_id = tower["id"]
        sliced = self.call("plate_slice", plates=0, timeout_s=120)
        plates = sliced["plates"]
        if (
            sliced["status"] != "done"
            or len(plates) != 1
            or plates[0]["index"] != 0
            or plates[0]["outcome"] != "ok"
            or not plates[0].get("layers")
            or self.tower()["id"] != tower_id
        ):
            raise RuntimeError("Orca did not finish slicing this Temperature tower.")
        self.require_no_post_processing()
        exported = self.call("project_export", format="gcode", path=str(path), plates=0)
        if (
            exported["export"] != "ok"
            or PureWindowsPath(exported["path"]) != path
            or self.tower()["id"] != tower_id
            or self.origin_slot_name() != preset
        ):
            raise RuntimeError("Orca did not confirm export of the originating tower.")
        self.origin = (preset, tower_id)
        return f"Exported {path.name} to plugin storage for {preset} in slot {ORIGIN_SLOT}."

    def require_origin(self, preset, tower_id):
        if self.origin_slot_name() != preset or self.tower()["id"] != tower_id:
            self.origin = None
            raise RuntimeError("The originating slot or tower changed. Generate a new proof.")

    def apply(self):
        if self.origin is None:
            raise RuntimeError("Generate and export a tower first.")
        preset, tower_id = self.origin
        self.isolated_data_dir()
        self.require_disposable(preset)
        self.require_origin(preset, tower_id)

        # A preset_name argument can reassign the slot. Bind its current mapping
        # instead, then verify what Orca actually bound before staging a value.
        transaction = orca.host.preset.filament.begin_update(slot_number=ORIGIN_SLOT)
        if transaction.target_name != preset or transaction.slot_number != ORIGIN_SLOT:
            self.origin = None
            raise RuntimeError("Orca bound a different filament. Generate a new proof.")
        self.require_origin(preset, tower_id)
        transaction.set(RESULT_KEY, RESULT_C)
        self.require_open()
        self.origin = None
        result = transaction.commit()
        if (
            result.target_name != preset
            or result.slot_number != ORIGIN_SLOT
            or result.slot_assignment_changed
            or list(result.keys) != [RESULT_KEY]
            or ORIGIN_SLOT not in result.shared_slots
            or not result.dirty
        ):
            return f"Orca completed the transaction. Inspect the value and unsaved state of {preset}."
        try:
            edited = self.setting(RESULT_KEY, "filament", filament_slot=ORIGIN_SLOT)
        except (orca.host.tools.ToolError, RuntimeError, KeyError, TypeError, StopIteration):
            edited = None
        if edited != RESULT_C:
            return f"Orca committed the edit to {preset}. Check its value and unsaved state in Filament settings."
        slots = ", ".join(map(str, result.shared_slots))
        return f"{preset} · 220°C · modified and unsaved. Affects filament slots {slots}."


class TemperatureProof(orca.script.ScriptPluginCapabilityBase):
    stop = None

    def get_name(self):
        return "Temperature API Proof"

    def execute(self):
        if self.stop is not None:
            return orca.ExecutionResult.success("The Temperature API Proof is already open.")

        inbox = SimpleQueue()
        closed = False
        pending = False

        def stop():
            nonlocal closed
            if not closed:
                closed = True
                inbox.put(None)

        def on_message(message):
            nonlocal pending
            action = message.get("action") if isinstance(message, dict) else None
            if not closed and not pending and action in ("generate", "apply"):
                pending = True
                inbox.put(action)

        self.stop = stop
        panel = None
        try:
            panel = orca.host.ui.create_dock_panel(
                html=PAGE, title="Temperature API Proof", width=330, height=280,
                on_message=on_message, on_close=stop,
            )
            proof = Proof(lambda: closed)
            while not closed:
                action = inbox.get()
                if closed:
                    break
                try:
                    status = proof.generate() if action == "generate" else proof.apply()
                except orca.host.tools.ToolError as exc:
                    if (exc.details or {}).get("code") == "tools_not_allowed":
                        status = "Allow OrcaSlicer Tools for this plugin, then retry the action."
                    else:
                        status = str(exc)
                except (RuntimeError, ValueError, IndexError, KeyError, TypeError, StopIteration) as exc:
                    status = str(exc) or "Orca did not return the required proof data."
                pending = False
                if not closed and panel.is_open():
                    panel.post({"status": status, "canApply": proof.origin is not None})
        finally:
            self.stop = None
            if panel is not None and panel.is_open():
                panel.close()

        return orca.ExecutionResult.success("The Temperature API Proof was closed.")

    def on_cancelled(self):
        if self.stop is not None:
            self.stop()


@orca.plugin
class Phase1Plugin(orca.base):
    def register_capabilities(self):
        orca.request_permissions(tools=True)
        orca.register_capability(TemperatureProof)

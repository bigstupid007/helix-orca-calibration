#!/usr/bin/env python3
"""Issue 17 offline fixture runner and file mirror. It never starts a print."""
from argparse import ArgumentParser
from base64 import b64encode
from hashlib import file_digest
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import subprocess
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "helix-orca-calibration" / "phase2"
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "helix-orca-calibration" / "phase2"
SCHEMA = "helix-orca-temperature/v2"
PLUGIN = "orcacal-phase2"
HELIX_SOURCE = "334379da65d5eb60e446c4f77110ba98bdbe197d"
DEVELOPER_SHA = "f8189ea6a0645aa0339ac894b2e8f0692cedb83b26dbb34459fb0318b37b9458"
IMAGE = "helix-orca-calibration-beta12:00a9fe6030c3"
LABEL = "helix-orca.phase2"
SCRIPTS = ROOT / "scripts"
DEFAULT_HOME_WIDGETS = ("printer_image", "print_status", "led", "fan_stack",
                        "temperature", "bed_temperature", "filament", "tips", "notifications")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def load_json(path):
    with path.open("rb") as stream:
        data = stream.read(256 * 1024 + 1)
    if len(data) > 256 * 1024:
        raise ValueError(f"Oversized proof record {path.name}")
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError(f"Invalid proof record {path.name}")
    return result


def atomic(path, data):
    temporary = path.with_suffix(".pending")
    temporary.write_bytes(data)
    temporary.replace(path)


def seed(run, portrait):
    if not (run / "inbox" / "authority.json").is_file():
        for relative in ("inbox", "config/plugin-data", "home", "files", "spool", "socket"):
            (run / relative).mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic(run / "inbox" / "authority.json", json.dumps({
            "schema": SCHEMA, "session": uuid.uuid4().hex,
        }).encode())
    config = run / "config" / "settings-test.json"
    if config.exists():
        return
    settings = load_json(CACHE / "release" / "config" / "settings.json.template")
    settings.update(wizard_completed=True, dark_mode=True, active_printer_id="default",
                    disable_sound=True, tour={"completed": True, "last_seen_version": 2})
    settings.setdefault("plugins", {})["enabled"] = {
        PLUGIN: {"permissions": ["storage", "moonraker_write"], "version": "0.1.0"},
    }
    printer = settings.setdefault("printers", {}).setdefault("default", {})
    printer.update(name="Phase 2 offline mock", moonraker_host="127.0.0.1", moonraker_port=1)
    printer.setdefault("hardware", {})["expected"] = [
        "neopixel chamber_light", "fan_generic nevermore", "controller_fan controller_fan",
        "filament_switch_sensor runout_sensor",
    ]
    widgets = [{"id": PLUGIN + "__tile", "col": 0, "row": 0,
                "colspan": 4, "rowspan": 2, "enabled": True}]
    widgets.extend({"id": name, "col": -1, "row": -1, "colspan": 1, "rowspan": 1, "enabled": False}
                   for name in DEFAULT_HOME_WIDGETS)
    printer["panel_widgets"] = {"home": {
        "grid": "8x12" if portrait else "12x8", "main_page_index": 0, "next_page_id": 1,
        "pages": [{"id": "main", "widgets": widgets}],
    }}
    atomic(config, json.dumps(settings).encode())


def docker(*arguments, **kwargs):
    return subprocess.run(["docker", *arguments], text=True, timeout=25, **kwargs)


def container(label):
    return "helix-orca-phase2-" + label


def inspect(run):
    result = docker("inspect", container(run.name), capture_output=True, check=False)
    if result.returncode:
        return None
    info = json.loads(result.stdout)[0]
    if (
        info["Config"]["Labels"].get(LABEL) != run.name
        or info["HostConfig"]["NetworkMode"] != "none"
        or not info["HostConfig"]["ReadonlyRootfs"]
        or "--test" not in info["Config"]["Cmd"]
        or "--real-moonraker" in info["Config"]["Cmd"]
    ):
        raise RuntimeError("Unexpected Phase 2 container identity or isolation.")
    return info


def start(run, size, layout, dpi, speed):
    width, height = map(int, size.split("x"))
    seed(run, height > width)
    binary = CACHE / "developer" / "helix-screen"
    if digest(binary) != DEVELOPER_SHA:
        raise RuntimeError("The Helix 1.1.1 developer binary does not match the pin.")
    if inspect(run):
        raise RuntimeError("Stop the existing isolated Phase 2 container before relaunch.")
    mounts = {
        str(CACHE / "release"): "/helix:ro",
        str(binary.parent): "/binary:ro",
        str(ROOT / "integration" / "phase2"): "/plugins:ro",
        str(run / "files"): "/mock-files:ro",
        str(run / "inbox"): "/mailbox/inbox:ro",
        # The separate writable config mount is Helix's native storage destination.
        str(run / "config" / "plugin-data"): "/mailbox/screen:ro",
        str(run / "config"): "/configuration",
        str(run / "home"): "/home/helix",
        str(run / "socket"): "/control",
    }
    variables = {
        "HOME": "/home/helix", "HELIX_CONFIG_DIR": "/configuration",
        "HELIX_DATA_DIR": "/helix", "HELIX_PLUGIN_DIR": "/plugins",
        "HELIX_MOCK_GCODE_DIR": "/mock-files", "HELIX_MOCK_PLUGINS_DIR": "/mailbox",
        "SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy",
    }
    args = ["run", "--detach", "--name", container(run.name), "--label", f"{LABEL}={run.name}",
            "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--user", f"{os.getuid()}:{os.getgid()}", "--tmpfs", "/tmp:rw,nosuid,nodev",
            "--security-opt", "no-new-privileges", "--workdir", "/helix",
            "--entrypoint", "/binary/helix-screen"]
    for source, destination in mounts.items():
        args.extend(("-v", f"{source}:{destination}"))
    for key, value in variables.items():
        args.extend(("-e", f"{key}={value}"))
    docker(*args, IMAGE, "--test", "--skip-wizard", "--skip-splash", "--no-sound", "--dark",
           "--remote-socket", "/control/helix.sock", "--size", size, "--layout", layout,
           "--dpi", str(dpi), "--sim-speed", str(speed), "--log-dest", "console", "-v", check=True)
    print(f"Helix {HELIX_SOURCE}, mock only, {size}. Private state {run}.")


def control(run, args):
    if not inspect(run):
        raise RuntimeError("The isolated native runtime is absent.")
    docker("exec", container(run.name), "/binary/helix-screen", "ctl", "--json",
           "-s", "/control/helix.sock", *args, check=True)


def ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def spare_command(command, operation):
    spec = spec_from_file_location("spare_access", SCRIPTS / "spare-access.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    answer = module.request("exec", command, timeout=60)
    if answer.get("exit_code") or answer.get("error") or answer.get("output_truncated"):
        raise RuntimeError(f"Spare Phase 2 {operation} failed: {answer.get('stderr') or answer.get('error')}")
    return json.loads(answer["stdout"])


def spare(run, operation):
    script = SCRIPTS / "spare-phase2.ps1"
    command = f"""
$Known = Join-Path $env:LOCALAPPDATA 'HelixOrcaCalibration\\windows-access\\devbox_known_hosts'
$Lines = & ssh.exe -o BatchMode=yes -o StrictHostKeyChecking=yes -o ClearAllForwardings=yes -o ('UserKnownHostsFile=' + $Known) dev@192.168.1.114 'cat {script}'
if ($LASTEXITCODE -ne 0) {{ throw 'Could not read the pinned test helper.' }}
$Text = ($Lines -join [char]10) + [char]10
$Hash = [Security.Cryptography.SHA256]::Create()
try {{
    $Actual = [BitConverter]::ToString($Hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text))).Replace('-','').ToLowerInvariant()
}} finally {{ $Hash.Dispose() }}
if ($Actual -cne '{digest(script)}') {{ throw 'The Phase 2 test helper digest differs.' }}
& ([scriptblock]::Create($Text)) -Operation {operation} -Run {ps_quote(run)} -Checkout {ps_quote(ROOT)}
"""
    return spare_command(command, operation)


def spare_mirror(run, session, screen="", export=""):
    source = (SCRIPTS / "spare-phase2-mirror.ps1").read_text()
    command = (
        f"& {{\n{source}\n}} -Run {ps_quote(run)} -Session {ps_quote(session)}"
        f" -Screen {ps_quote(screen)} -Export {ps_quote(export)}"
    )
    return spare_command(command, "sync" if not export else "fetch export")


def sync(run):
    binding = load_json(run / "inbox" / "authority.json")
    session = binding.get("session")
    if binding.get("schema") != SCHEMA or not isinstance(session, str) or not re.fullmatch(r"[a-f0-9]{32}", session):
        raise ValueError("Invalid proof run identity.")
    screen_path = run / "config" / "plugin-data" / f"{PLUGIN}.json"
    screen = ""
    if screen_path.exists():
        record = load_json(screen_path).get("run")
        if record:
            data = json.dumps(record, ensure_ascii=True, separators=(",", ":")).encode("ascii")
            if len(data) > 2500:
                raise ValueError("Oversized Helix mailbox record.")
            screen = b64encode(data).decode("ascii")
    receipt = spare_mirror(run, session, screen=screen)
    receive(run, receipt.get("record"), session)
    return {"sent": receipt["sent"], "received": receipt.get("record") is not None}


def receive(run, record, session):
    if record is None:
        return
    seq = record.get("sequence")
    if (
        record.get("schema") != SCHEMA or record.get("session") != session
        or type(seq) is not int or not 1 <= seq <= 1000
        or record.get("job") != f"{session}-{seq}"
    ):
        raise ValueError("Spare sent a receipt outside the isolated run.")
    if record["phase"] == "ready":
        sha = record.get("digest", "")
        size = record.get("bytes")
        job = record["job"]
        if (
            not re.fullmatch(r"[a-f0-9]{64}", sha) or type(size) is not int or not 0 < size <= 8 * 1024 * 1024
            or record.get("export") != f"phase2-{job}.gcode"
            or record.get("file") != f"phase2-{job}-{sha}.gcode"
        ):
            raise ValueError("Invalid export receipt.")
        artifact = run / "files" / record["file"]
        if not artifact.exists():
            transferred = run / "spool" / record["export"]
            spare_mirror(run, session, export=record["export"])
            if transferred.stat().st_size != size or digest(transferred) != sha:
                raise ValueError("Spare export differs from its receipt.")
            # The native printer sees a new file only after all bytes match.
            atomic(artifact, transferred.read_bytes())
            artifact.chmod(0o400)
        if artifact.stat().st_size != size or digest(artifact) != sha:
            raise ValueError("The retained mock-printer artifact differs from its receipt.")
    data = json.dumps(record, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    atomic(run / "inbox" / "orca.json", data)


def main():
    os.umask(0o077)
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="proof")
    sub = parser.add_subparsers(dest="op", required=True)
    launch = sub.add_parser("start")
    launch.add_argument("--size", default="800x480")
    launch.add_argument("--layout", default="standard", choices=("standard", "portrait", "ultrawide"))
    launch.add_argument("--dpi", type=int, default=160)
    launch.add_argument("--speed", type=int, default=25)
    ctl = sub.add_parser("ctl")
    ctl.add_argument("arguments", nargs="+")
    for operation in ("stop", "stage", "launch", "inspect", "fingerprint", "sync"):
        sub.add_parser(operation)
    mirror = sub.add_parser("mirror")
    mirror.add_argument("--seconds", type=int, default=120)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,24}", args.run):
        parser.error("Use an isolated run name with lowercase ASCII letters, digits and hyphens.")
    run = STATE / args.run
    if args.op == "start":
        start(run, args.size, args.layout, args.dpi, args.speed)
    elif args.op == "stop":
        if inspect(run):
            docker("stop", "-t", "4", container(run.name), check=True)
            docker("rm", container(run.name), check=True)
    elif args.op == "ctl":
        control(run, args.arguments)
    elif args.op in ("sync", "mirror"):
        end = time.monotonic() + (args.seconds if args.op == "mirror" else 0)
        while True:
            result = sync(run)
            if time.monotonic() >= end:
                print(json.dumps(result))
                break
            time.sleep(1)
    else:
        print(json.dumps(spare(run, args.op)))


if __name__ == "__main__":
    main()

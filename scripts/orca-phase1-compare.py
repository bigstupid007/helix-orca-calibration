#!/usr/bin/env python3
"""Compare native UI and plugin Temperature G-code from an identical Phase 1 fixture."""

import argparse
from hashlib import sha256
from itertools import groupby, zip_longest
import json
from pathlib import Path
import re


EXPECTED_BANDS = [225, 220, 215]
LAYER_Z = re.compile(rb";\s*(?:Z:|Z_HEIGHT:)\s*([0-9.]+)")
HEATER = re.compile(rb"M10[49](?:\s|$)", re.IGNORECASE)
HEATER_SETPOINT = re.compile(rb"(?:^|\s)[SR](-?[0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)


def inspect(path):
    raw = path.read_bytes()
    commands = []
    layer_z = []
    temperatures = []
    for line in raw.splitlines():
        layer = LAYER_Z.match(line.strip())
        if layer:
            layer_z.append(float(layer[1]))
        command = line.partition(b";")[0].strip()
        if not command:
            continue
        commands.append(command)
        if HEATER.match(command) and (setpoint := HEATER_SETPOINT.search(command)):
            temperatures.append({
                "degrees_c": float(setpoint[1]),
                "layer_z_mm": layer_z[-1] if layer_z else None,
            })

    # Startup may use a lower standby temperature before establishing the first
    # layer setpoint. Keep the final startup value and every nonzero layer value.
    starting = [event["degrees_c"] for event in temperatures if event["layer_z_mm"] is None]
    printing = [
        event["degrees_c"] for event in temperatures
        if event["layer_z_mm"] is not None and event["degrees_c"] > 0
    ]
    bands = [temperature for temperature, _ in groupby(
        [temperature for temperature in starting[-1:] if temperature > 0] + printing
    )]
    return {
        "bytes": len(raw),
        "sha256": sha256(raw).hexdigest(),
        "executable_commands": len(commands),
        "executable_sha256": sha256(b"\n".join(commands)).hexdigest(),
        "layer_count": len(layer_z),
        "max_layer_z_mm": max(layer_z, default=None),
        "heater_setpoints": temperatures,
        "temperature_bands_c": bands,
    }, commands, layer_z


def compare(native, plugin):
    native_data, native_commands, native_layers = inspect(native)
    plugin_data, plugin_commands, plugin_layers = inspect(plugin)
    first_difference = next(
        (index for index, pair in enumerate(zip_longest(native_commands, plugin_commands), 1)
         if pair[0] != pair[1]),
        None,
    )
    expected_bands = (
        native_data["temperature_bands_c"] == plugin_data["temperature_bands_c"] == EXPECTED_BANDS
    )
    same_layers = bool(native_layers) and native_layers == plugin_layers
    return {
        "native_ui": native_data,
        "plugin": plugin_data,
        "identical_bytes": native_data["sha256"] == plugin_data["sha256"],
        "same_layer_heights": same_layers,
        "first_different_executable_command": first_difference,
        "expected_temperature_bands": expected_bands,
        "pass": expected_bands and same_layers and first_difference is None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native_ui", type=Path)
    parser.add_argument("plugin", type=Path)
    args = parser.parse_args()
    report = compare(args.native_ui, args.plugin)
    print(json.dumps(report, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

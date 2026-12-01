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
MOVEMENT = re.compile(rb"G0?[0-3](?:\s|$)", re.IGNORECASE)
EXTRUDER_MODE = re.compile(rb"M8([23])(?:\s|$)", re.IGNORECASE)
RESET_POSITION = re.compile(rb"G92(?:\s|$)", re.IGNORECASE)
XY_AXIS = re.compile(rb"(?:^|\s)[XY]-?[0-9.]+", re.IGNORECASE)
EXTRUSION = re.compile(rb"(?:^|\s)E([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))", re.IGNORECASE)


def inspect(path):
    raw = path.read_bytes()
    commands = []
    layer_z = []
    temperatures = []
    printed_layers = {temperature: set() for temperature in EXPECTED_BANDS}
    temperature = None
    extruder_position = 0.0
    relative_extrusion = False
    for line in raw.splitlines():
        layer = LAYER_Z.match(line.strip())
        if layer:
            layer_z.append(float(layer[1]))
        command = line.partition(b";")[0].strip()
        if not command:
            continue
        commands.append(command)
        if HEATER.match(command) and (setpoint := HEATER_SETPOINT.search(command)):
            temperature = float(setpoint[1])
            temperatures.append({
                "degrees_c": temperature,
                "layer_z_mm": layer_z[-1] if layer_z else None,
            })
        if mode := EXTRUDER_MODE.match(command):
            relative_extrusion = mode[1] == b"3"
        elif operand := EXTRUSION.search(command):
            position = float(operand[1])
            if RESET_POSITION.match(command):
                extruder_position = position
            elif MOVEMENT.match(command):
                delta = position if relative_extrusion else position - extruder_position
                extruder_position += delta
                if delta > 0 and layer_z and temperature in printed_layers and XY_AXIS.search(command):
                    printed_layers[temperature].add(layer_z[-1])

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
    printed_bands = [
        {"degrees_c": temperature, "first_z_mm": min(layers), "last_z_mm": max(layers)}
        for temperature, layers in printed_layers.items() if layers
    ]
    return {
        "bytes": len(raw),
        "sha256": sha256(raw).hexdigest(),
        "executable_commands": len(commands),
        "executable_sha256": sha256(b"\n".join(commands)).hexdigest(),
        "layer_count": len(layer_z),
        "max_layer_z_mm": max(layer_z, default=None),
        "heater_setpoints": temperatures,
        "temperature_bands_c": bands,
        "printed_bands": printed_bands,
    }, commands, layer_z


def compare(native, plugin):
    native_data, native_commands, native_layers = inspect(native)
    plugin_data, plugin_commands, plugin_layers = inspect(plugin)
    distinct = not native.samefile(plugin)
    first_difference = next(
        (index for index, pair in enumerate(zip_longest(native_commands, plugin_commands), 1)
         if pair[0] != pair[1]),
        None,
    )
    expected_bands = (
        native_data["temperature_bands_c"] == plugin_data["temperature_bands_c"] == EXPECTED_BANDS
    )
    same_layers = bool(native_layers) and native_layers == plugin_layers
    printed_bands = native_data["printed_bands"]
    same_printed_bands = (
        printed_bands == plugin_data["printed_bands"]
        and [band["degrees_c"] for band in printed_bands] == EXPECTED_BANDS
        and all(
            lower["last_z_mm"] < upper["first_z_mm"]
            for lower, upper in zip(printed_bands, printed_bands[1:])
        )
    )
    return {
        "native_ui": native_data,
        "plugin": plugin_data,
        "distinct_artifacts": distinct,
        "identical_bytes": native_data["sha256"] == plugin_data["sha256"],
        "same_layer_heights": same_layers,
        "first_different_executable_command": first_difference,
        "expected_temperature_bands": expected_bands,
        "same_printed_bands": same_printed_bands,
        "pass": distinct and expected_bands and same_layers and same_printed_bands and first_difference is None,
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

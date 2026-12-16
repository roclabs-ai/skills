#!/usr/bin/env python3
"""Generate the default-deny bench-review inventory for every effective HMI write control.

The generated files are evidence/templates only. They never enable a Modbus
write; config/modbus-map.csv remains the executable source of truth.
"""

from __future__ import print_function

import argparse
import collections
import csv
import hashlib
import json
import os
import sys


from product_profile import ROOT
import generate_lvgl_screens as generator


DEFAULT_MODEL = os.path.join(ROOT, "outputs", "fstudio-screen-model", "screens.json")
DEFAULT_BINDINGS = os.path.join(
    ROOT, "outputs", "modbus-points-20251212", "2代主控-20251212-Modbus点位明细.json"
)
DEFAULT_MAP = os.path.join(ROOT, "config", "modbus-map.csv")
DEFAULT_CSV = os.path.join(ROOT, "outputs", "modbus-write-review", "controls.csv")
DEFAULT_POINTS_CSV = os.path.join(ROOT, "outputs", "modbus-write-review", "points.csv")
DEFAULT_MARKDOWN = os.path.join(ROOT, "outputs", "modbus-write-review", "summary.md")

FIELDS = [
    "control_key", "screen_zh", "screen_en", "screen_es", "screen_uuid",
    "source_file", "component_id", "component_type", "label_zh", "label_en",
    "label_es", "control_kind", "source_action_type", "source_func_type",
    "source_operation", "source_default_operation", "notification_phase",
    "source_pulse_ms", "point_id", "logical_addr", "station", "main_addr",
    "pdu_offset", "base_addr", "write_fc", "data_type", "byte_order", "scale",
    "value_offset", "min_value", "max_value", "read_point", "required_level",
    "auto_password_prompt", "safety_level", "map_confirmed", "write_enabled",
    "overall_status", "required_reviews", "review_evidence", "reviewer",
    "review_date",
]

POINT_FIELDS = [
    "point_id", "logical_addr", "station", "main_addr", "pdu_offset", "base_addr",
    "write_fc", "data_type", "byte_order", "scale", "value_offset", "min_value",
    "max_value", "safety_level", "control_count", "screens", "control_kinds",
    "source_operations", "source_default_operation_count", "source_pulse_ms",
    "required_levels", "control_set_sha256", "map_confirmed", "write_enabled",
    "overall_status",
]

OPERATION_NAMES = {
    "UI_ACTION_OP_ON": "on",
    "UI_ACTION_OP_OFF": "off",
    "UI_ACTION_OP_TOGGLE": "toggle",
    "UI_ACTION_OP_RESET": "reset",
    "UI_ACTION_OP_ON_PULSE": "on-pulse",
    "UI_ACTION_OP_OFF_PULSE": "off-pulse",
    "UI_ACTION_OP_CONSTANT": "constant",
}


def ensure_parent(path):
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)


def compact_text(value):
    return " ".join((value or "").replace("\r", "\n").split())


def action_targets_point(action, point_row):
    if action.get("type") not in ("BitSwitchAction", "ControlNotifyBitAction"):
        return False
    for node in action.get("address_nodes", []):
        if node.get("device_id") != generator.COM1_MODBUS_DEVICE_ID:
            continue
        try:
            main_address = int(node.get("main_address") or node.get("sub_address") or -1)
        except ValueError:
            continue
        if main_address == int(point_row["main_addr"]):
            return True
    return False


def source_action_metadata(source_widget, point_row):
    actions = [action for action in source_widget.get("actions", [])
               if action_targets_point(action, point_row)]
    if not actions:
        return {
            "source_action_type": "",
            "source_func_type": "",
            "source_default_operation": "0",
            "notification_phase": "",
        }
    action_types = sorted(set(action.get("type", "") for action in actions))
    funcs = sorted(set(action.get("FuncType", "") for action in actions))
    phases = sorted(set(action.get("notification_phase", "") for action in actions
                        if action.get("notification_phase")))
    return {
        "source_action_type": ";".join(action_types),
        "source_func_type": ";".join(value or "<default:on>" for value in funcs),
        "source_default_operation": "1" if any(not action.get("FuncType", "")
                                                   for action in actions) else "0",
        "notification_phase": ";".join(phases),
    }


def required_reviews(point, control_kind, default_operation, pulse_ms):
    reviews = [
        "address-base", "function-code", "operation", "permission",
        "mcu-interlock", "readback", "bench-no-actuator",
    ]
    if control_kind == "numeric-input":
        reviews.extend(["range", "scale-encoding"])
    elif control_kind == "text-input":
        reviews.extend(["text-register-packing", "text-length-and-span"])
    if default_operation == "1":
        reviews.append("source-default-operation")
    if pulse_ms > 0:
        reviews.append("pulse-width-applicability")
    if point["data_type"] in ("u32", "s32"):
        reviews.append("register-word-order")
    return ";".join(reviews)


def build_rows(model, bindings, map_rows):
    screens = model["screens"]
    known = dict(
        (screen["uuid"],
         (screen["name"],
          generator.ENGLISH_TITLES.get(screen["name"], screen["name"]),
          generator.SPANISH_TITLES.get(screen["name"], screen["name"])))
        for screen in screens
    )
    point_map = dict((row["point_id"], row) for row in map_rows)
    rows = []

    for screen in screens:
        source_widgets = dict(
            ((str(widget.get("component_id", "")), widget.get("type", "")), widget)
            for widget in screen["widgets"]
        )
        for widget in generator.selected_widgets(screen, known, bindings):
            point_id = widget["write_point"]
            if point_id == "UI_POINT_NONE":
                continue
            point = point_map.get(point_id)
            if point is None:
                raise ValueError("write control references unknown point: " + point_id)
            source_widget = source_widgets.get(
                (str(widget["component_id"]), widget.get("source_type", "")), {}
            )
            modbus_actions = [action for action in widget["control_actions"]
                              if action["kind"] == "UI_CONTROL_ACTION_MODBUS_BIT" and
                              action["point"] == point_id]
            if widget["input_kind"] == "UI_INPUT_NUMERIC":
                control_kind = "numeric-input"
                operation = "numeric-write"
            elif widget["input_kind"] == "UI_INPUT_TEXT":
                control_kind = "text-input"
                operation = "text-write"
            elif modbus_actions:
                control_kind = "bit-notification" if any(
                    action.get("type") == "ControlNotifyBitAction"
                    for action in source_widget.get("actions", [])
                ) else "bit-action"
                operations = sorted(set(OPERATION_NAMES.get(action["operation"], "unknown")
                                        for action in modbus_actions))
                operation = ";".join(operations)
            else:
                raise ValueError("effective write control has no executable semantics: %s/%s" %
                                 (screen["name"], widget["component_id"]))

            metadata = source_action_metadata(source_widget, point)
            pulse_ms = max([action["pulse_ms"] for action in modbus_actions] or [0])
            runtime_enabled = (point.get("access") in ("write", "readwrite") and
                               control_kind != "text-input")
            row = {
                "control_key": "%s:%s:%s" %
                               (screen["uuid"], widget["component_id"], point_id),
                "screen_zh": screen["name"],
                "screen_en": known[screen["uuid"]][1],
                "screen_es": known[screen["uuid"]][2],
                "screen_uuid": screen["uuid"],
                "source_file": screen["source_file"],
                "component_id": str(widget["component_id"]),
                "component_type": source_widget.get("type", ""),
                "label_zh": compact_text(widget["label_zh"]),
                "label_en": compact_text(widget["label_en"]),
                "label_es": compact_text(widget["label_es"]),
                "control_kind": control_kind,
                "source_action_type": metadata["source_action_type"],
                "source_func_type": metadata["source_func_type"],
                "source_operation": operation,
                "source_default_operation": metadata["source_default_operation"],
                "notification_phase": metadata["notification_phase"],
                "source_pulse_ms": str(pulse_ms),
                "point_id": point_id,
                "logical_addr": point["logical_addr"],
                "station": point["station"],
                "main_addr": point["main_addr"],
                "pdu_offset": point["pdu_offset"],
                "base_addr": point["base_addr"],
                "write_fc": point["write_fc"],
                "data_type": point["data_type"],
                "byte_order": point["byte_order"],
                "scale": point["scale"],
                "value_offset": point["value_offset"],
                "min_value": point["min_value"],
                "max_value": point["max_value"],
                "read_point": widget["read_point"],
                "required_level": str(widget["required_level"]),
                "auto_password_prompt": str(widget["auto_password_prompt"]),
                "safety_level": point["safety_level"],
                "map_confirmed": point["confirmed"],
                "write_enabled": point["write_enabled"],
                "overall_status": "enabled" if runtime_enabled else "unsupported",
                "required_reviews": required_reviews(
                    point, control_kind, metadata["source_default_operation"], pulse_ms
                ),
                "review_evidence": "",
                "reviewer": "",
                "review_date": "",
            }
            rows.append(row)

    rows.sort(key=lambda row: (row["point_id"].split("_")[1],
                               int(row["main_addr"]), row["screen_zh"],
                               int(row["component_id"] or 0)))
    return rows


def build_point_rows(control_rows):
    grouped = collections.defaultdict(list)
    for row in control_rows:
        grouped[row["point_id"]].append(row)
    point_rows = []
    for point_id, controls in grouped.items():
        first = controls[0]
        protocol_line = "%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s" % (
            first["logical_addr"], first["station"], first["pdu_offset"],
            first["base_addr"], first["write_fc"], first["data_type"],
            first["byte_order"], first["scale"], first["value_offset"],
            first["min_value"], first["max_value"], first["safety_level"],
        )
        canonical = protocol_line + "\n" + "\n".join(sorted(
            "%s|%s|%s|%s|%s|%s|%s|%s|%s|%s" % (
                row["control_key"], row["control_kind"], row["source_action_type"],
                row["source_operation"], row["source_default_operation"],
                row["notification_phase"], row["source_pulse_ms"], row["read_point"],
                row["required_level"], row["auto_password_prompt"],
            ) for row in controls
        ))
        point_rows.append({
            "point_id": point_id,
            "logical_addr": first["logical_addr"],
            "station": first["station"],
            "main_addr": first["main_addr"],
            "pdu_offset": first["pdu_offset"],
            "base_addr": first["base_addr"],
            "write_fc": first["write_fc"],
            "data_type": first["data_type"],
            "byte_order": first["byte_order"],
            "scale": first["scale"],
            "value_offset": first["value_offset"],
            "min_value": first["min_value"],
            "max_value": first["max_value"],
            "safety_level": first["safety_level"],
            "control_count": str(len(controls)),
            "screens": ";".join(sorted(set(row["screen_zh"] for row in controls))),
            "control_kinds": ";".join(sorted(set(row["control_kind"]
                                                   for row in controls))),
            "source_operations": ";".join(sorted(set(row["source_operation"]
                                                        for row in controls))),
            "source_default_operation_count": str(sum(
                row["source_default_operation"] == "1" for row in controls
            )),
            "source_pulse_ms": ";".join(sorted(
                set(row["source_pulse_ms"] for row in controls), key=lambda value: int(value)
            )),
            "required_levels": ";".join(sorted(
                set(row["required_level"] for row in controls), key=lambda value: int(value)
            )),
            "control_set_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            "map_confirmed": first["map_confirmed"],
            "write_enabled": first["write_enabled"],
            "overall_status": first["overall_status"],
        })
    point_rows.sort(key=lambda row: (0 if row["point_id"].startswith("MB_COIL_") else 1,
                                     int(row["main_addr"])))
    return point_rows


def write_csv(path, rows, fields=FIELDS):
    ensure_parent(path)
    with open(path, "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def counter_text(counter):
    return ", ".join("%s=%d" % (key, counter[key]) for key in sorted(counter))


def write_markdown(path, rows):
    ensure_parent(path)
    kinds = collections.Counter(row["control_kind"] for row in rows)
    operations = collections.Counter(row["source_operation"] for row in rows)
    points = set(row["point_id"] for row in rows)
    enabled = sum(row["overall_status"] == "enabled" for row in rows)
    notifications = [row for row in rows if row["control_kind"] == "bit-notification"]
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("# Modbus write-control bench review\n\n")
        stream.write("Generated from the frozen FStudio model and `config/modbus-map.csv`. ")
        stream.write("Runtime policy is derived from point access/type plus UI permissions.\n\n")
        stream.write("- Effective write controls: **%d**\n" % len(rows))
        stream.write("- Unique candidate write points: **%d**\n" % len(points))
        stream.write("- Runtime-enabled controls: **%d**\n" % enabled)
        stream.write("- Control kinds: `%s`\n" % counter_text(kinds))
        stream.write("- Source operations: `%s`\n\n" % counter_text(operations))
        stream.write("## Enabled FStudio operation notifications\n\n")
        stream.write("| Screen | Component | Point | Phase | Operation | Status |\n")
        stream.write("| --- | ---: | --- | --- | --- | --- |\n")
        for row in notifications:
            stream.write("| %s | %s | %s | %s | %s | %s |\n" % (
                row["screen_zh"], row["component_id"], row["logical_addr"],
                row["notification_phase"], row["source_operation"],
                row["overall_status"],
            ))
        stream.write("\n## Runtime rule\n\n")
        stream.write("Mapped write points are enabled by `access`, then constrained by type/range, ")
        stream.write("and UI permission. UInt32/Int32 values use FC16 with the locally verified ")
        stream.write("low-word-first order. FStudio `Reset` writes ON while pressed and OFF ")
        stream.write("when released; it has no fixed pulse duration. A stored `PulseWidth` on ")
        stream.write("a non-pulse action is inactive. Text packing remains unsupported. Review ")
        stream.write("evidence remains informational and does not act as a global runtime ")
        stream.write("whitelist.\n")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--bindings", default=DEFAULT_BINDINGS)
    parser.add_argument("--map-csv", default=DEFAULT_MAP)
    parser.add_argument("--output-csv", default=DEFAULT_CSV)
    parser.add_argument("--output-points-csv", default=DEFAULT_POINTS_CSV)
    parser.add_argument("--output-markdown", default=DEFAULT_MARKDOWN)
    return parser.parse_args()


def main():
    args = parse_args()
    with open(args.model, "r", encoding="utf-8") as stream:
        model = json.load(stream)
    with open(args.map_csv, "r", encoding="utf-8", newline="") as stream:
        map_rows = list(csv.DictReader(stream))
    bindings = generator.load_binding_index(args.bindings)
    rows = build_rows(model, bindings, map_rows)
    point_rows = build_point_rows(rows)
    write_csv(args.output_csv, rows)
    write_csv(args.output_points_csv, point_rows, POINT_FIELDS)
    write_markdown(args.output_markdown, rows)
    print("Generated %d effective write controls across %d candidate points" %
          (len(rows), len(set(row["point_id"] for row in rows))))
    print("Controls CSV: " + args.output_csv)
    print("Points CSV: " + args.output_points_csv)
    print("Markdown: " + args.output_markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())

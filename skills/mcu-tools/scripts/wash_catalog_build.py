#!/usr/bin/env python3
"""Build the LVGL-free business catalog from already-selected screen widgets.

Python 3.5 compatible. Raises ValueError before any file is written when an
operation identity is duplicated. Short component ids are trace data only.
"""
from __future__ import print_function

import csv
import os


def designated(fields):
    """Name every field so a struct reorder cannot silently assign the wrong value."""
    return "    {\n" + "".join("        .%s = %s,\n" % pair for pair in fields) + "    },"

ADVANCED_SETTINGS_UUID = "90bed345-949f-4436-9f9f-3eb22ad056e5"
MAIN_SCREEN_UUID = "c5c9a9e2-f453-4568-b611-242d6f281ba4"
MAINTENANCE_SCREEN_UUID = "f5bf1894-608d-4bc1-94a6-b539925f3a82"
PARAMETER_SETTINGS_UUID = "7829bd7e-090e-44b6-acc4-034e9ec67f88"
OPTIONS_SCREEN_UUID = "d2518794-d1a8-417e-93d8-196bba4995bf"
WATER_SCREEN_UUID = "ec7a995e-7d3b-43bf-94a0-94216d91eb6c"
LOCAL_REGISTER_RW = 65789

# FStudio exposes these controls and page entrances only for selected machine
# categories. Their display conditions encode that availability, but
# FStudio leaves operate_conditions empty. Keep this explicit: most display
# conditions only change presentation and must not become command interlocks.
MACHINE_FEATURE_GUARDS = {
    (MAIN_SCREEN_UUID, "a8ddd871-2221-4ede-b839-4eab251ae0df"): ("MB_COIL_14", (1, 2)),
    (MAIN_SCREEN_UUID, "1ccaf485-03b9-43cb-aed7-f80138cd17d4"): ("MB_COIL_17", (1,)),
    (MAIN_SCREEN_UUID, "0698d78b-9a3d-40be-82a2-fa71c414449c"): ("MB_COIL_13", (1, 2)),
    (MAINTENANCE_SCREEN_UUID, "b23da698-53ed-4afa-bce5-f3019a539940"): ("UI_POINT_NONE", (3, 4)),
    (MAINTENANCE_SCREEN_UUID, "363d3da7-f7a5-4fd8-b195-38b008dc6801"): ("UI_POINT_NONE", (3,)),
    (MAINTENANCE_SCREEN_UUID, "d8dc8780-be67-468e-9d98-7251da5e7e98"): ("UI_POINT_NONE", (1,)),
    (MAINTENANCE_SCREEN_UUID, "78950bd2-498f-468a-a528-6bd786d2ef0a"): ("UI_POINT_NONE", (1, 2)),
    (MAINTENANCE_SCREEN_UUID, "1123b573-9a0c-47c3-90c0-38ebf573a861"): ("UI_POINT_NONE", (2,)),
    (PARAMETER_SETTINGS_UUID, "c0ebdecf-297b-4191-8aeb-b007a4bd43e3"): ("MB_COIL_10", (3, 4, 1)),
    (OPTIONS_SCREEN_UUID, "d52b3e0b-ea54-42e0-810c-cd207ed123ba"): ("MB_COIL_34", (1,)),
    (WATER_SCREEN_UUID, "d1ffe53a-8555-4ae7-a047-30591251153c"): ("MB_COIL_82", (1,)),
}

INTERACTION = {
    "UI_ACTION_EVENT_CLICK": "click",
    "UI_ACTION_EVENT_SCREEN_ENTER": "screen_enter",
    "UI_ACTION_EVENT_SCREEN_QUIT": "screen_quit",
    "UI_ACTION_EVENT_SLIDE_LEFT": "slide_left",
    "UI_ACTION_EVENT_SLIDE_RIGHT": "slide_right",
}

UNSUPPORTED_KINDS = (
    "UI_CONTROL_ACTION_FLINK_BIT",
    "UI_CONTROL_ACTION_FLINK_WORD",
    "UI_CONTROL_ACTION_DATA_TRANSFER",
    "UI_CONTROL_ACTION_SYSTEM",
    "UI_CONTROL_ACTION_KEYBOARD",
)

CLICK_SKIP = ("UI_CONTROL_ACTION_NONE", "UI_CONTROL_ACTION_CONTROL_BAR")


def wash_symbol(token):
    if token is None:
        return "0"
    text = str(token)
    if text.startswith("UI_"):
        return "WASH_" + text[3:]
    return text


def operation_id(screen_uuid, widget_uuid, interaction):
    return "%s|%s|%s" % (screen_uuid or "", widget_uuid or "", interaction)


def machine_restricted(screen_uuid, widget):
    return (screen_uuid == ADVANCED_SETTINGS_UUID and
            widget.get("kind") == "UI_WIDGET_BUTTON" and
            str(widget.get("component_id", "")) == "2" and
            widget.get("write_point") == "MB_COIL_19")


def load_writable_points(map_csv):
    """None when the map is absent: do not invent extra write rejections."""
    if not map_csv or not os.path.isfile(map_csv):
        return None
    writable = set()
    with open(map_csv, "r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        for row in reader:
            access = (row.get("access") or "").strip().lower()
            if access in ("write", "readwrite"):
                writable.add((row.get("point_id") or "").strip())
    return writable


def point_writable(point, writable):
    if point in (None, "", "UI_POINT_NONE", "WASH_POINT_NONE"):
        return True
    if writable is None:
        return True
    return point in writable


def disabled_input(widget):
    return (widget.get("input_kind") != "UI_INPUT_NONE" and
            widget.get("write_point") == "UI_POINT_NONE" and
            not (widget.get("input_kind") == "UI_INPUT_NUMERIC" and
                 int(widget.get("input_register_id") or 0) == LOCAL_REGISTER_RW) and
            widget.get("input_kind") != "UI_INPUT_LOCK_PASSWORD")


def click_wanted(widget):
    if widget.get("write_point") != "UI_POINT_NONE":
        return True
    if widget.get("input_kind") != "UI_INPUT_NONE":
        return True
    action = widget.get("action") or "UI_ACTION_NONE"
    if action not in ("UI_ACTION_NONE", "UI_ACTION_CONTROL_BAR"):
        return True
    for step in widget.get("control_actions") or []:
        if step.get("event", "UI_ACTION_EVENT_CLICK") == "UI_ACTION_EVENT_CLICK" and \
                step.get("kind") not in CLICK_SKIP:
            return True
    return False


def operate_conditions(widget):
    operate = widget.get("operate_conditions") or []
    display = widget.get("display_conditions") or []
    combined = widget.get("conditions") or []
    if not operate and not display and combined:
        return combined
    return operate


def business_conditions(screen_uuid, widget):
    conditions = list(operate_conditions(widget))
    guard = MACHINE_FEATURE_GUARDS.get((screen_uuid, widget.get("source_uuid")))
    if guard is None:
        return conditions
    write_point, categories = guard
    display = widget.get("display_conditions") or []
    if widget.get("kind") != "UI_WIDGET_BUTTON" or widget.get("write_point") != write_point:
        raise ValueError("Machine feature guard target changed: %s" % widget.get("source_uuid"))
    expected = []
    for index, category in enumerate(categories):
        expected.append({
            "source": "UI_CONDITION_SOURCE_LOCAL",
            "register_id": LOCAL_REGISTER_RW,
            "address": 100,
            "expected_a": category,
            "expected_b": 0,
            "comparator_a": "UI_CONDITION_EQUAL",
            "comparator_b": "UI_CONDITION_NONE",
            "relation": "UI_CONDITION_AND" if index == 0 else "UI_CONDITION_OR",
            "within_relation": "UI_CONDITION_AND",
        })
    if display != expected or (conditions and conditions != expected):
        raise ValueError("Machine feature guard source changed: %s" % widget.get("source_uuid"))
    return expected


def step_unsupported(step, screen_path):
    if screen_path:
        return False
    return step.get("kind") in UNSUPPORTED_KINDS


def copy_step(step, index):
    return {
        "argument": step.get("argument") or "",
        "address": int(step.get("address") or 0),
        "address2": int(step.get("address2") or 0),
        "register_id": int(step.get("register_id") or 0),
        "register_id2": int(step.get("register_id2") or 0),
        "value": int(step.get("value") or 0),
        "point": step.get("point") or "UI_POINT_NONE",
        "pulse_ms": int(step.get("pulse_ms") or 0),
        "kind": step.get("kind") or "UI_CONTROL_ACTION_NONE",
        "event": step.get("event") or "UI_ACTION_EVENT_CLICK",
        "operation": step.get("operation") or "UI_ACTION_OP_NONE",
        "step_index": index,
    }


def blank_operation(screen_uuid, widget_uuid, interaction, label):
    return {
        "id": operation_id(screen_uuid, widget_uuid, interaction),
        "screen_uuid": screen_uuid or "",
        "widget_uuid": widget_uuid or "",
        "component_id": "",
        "interaction": interaction,
        "label_zh": label or "",
        "read_point": "UI_POINT_NONE",
        "write_point": "UI_POINT_NONE",
        "supported": 1,
        "machine_restricted": 0,
        "widget_kind": "UI_WIDGET_TEXT",
        "input_kind": "UI_INPUT_NONE",
        "input_min": 0,
        "input_max": 0,
        "input_has_range": 0,
        "input_register_id": 0,
        "input_address": 0,
        "required_level": 0,
        "controls_user_level": 0,
        "auto_password_prompt": 0,
        "min_press_ms": 0,
        "steps": [],
        "conditions": [],
    }


def fill_widget(op, widget):
    op["component_id"] = str(widget.get("component_id") or "")
    op["label_zh"] = widget.get("label_zh") or ""
    op["read_point"] = widget.get("read_point") or "UI_POINT_NONE"
    op["write_point"] = widget.get("write_point") or "UI_POINT_NONE"
    op["widget_kind"] = widget.get("kind") or "UI_WIDGET_TEXT"
    op["input_kind"] = widget.get("input_kind") or "UI_INPUT_NONE"
    op["input_min"] = int(widget.get("input_min") or 0)
    op["input_max"] = int(widget.get("input_max") or 0)
    op["input_has_range"] = 1 if widget.get("input_has_range") else 0
    op["input_register_id"] = int(widget.get("input_register_id") or 0)
    op["input_address"] = int(widget.get("input_address") or 0)
    op["required_level"] = int(widget.get("required_level") or 0)
    op["controls_user_level"] = 1 if widget.get("controls_user_level") else 0
    op["auto_password_prompt"] = 1 if widget.get("auto_password_prompt") else 0
    op["min_press_ms"] = int(widget.get("min_press_ms") or 0)
    op["conditions"] = business_conditions(op["screen_uuid"], widget)
    op["machine_restricted"] = 1 if machine_restricted(op["screen_uuid"], widget) else 0


def mark_support(op, writable, screen_path):
    supported = True
    if op["input_kind"] == "UI_INPUT_TEXT":
        supported = False
    if op["input_kind"] == "UI_INPUT_LOCK_PASSWORD" and op["interaction"] == "input":
        # Passwords use the dedicated string-based save path, never an int32 input.
        supported = False
    if not screen_path and disabled_input({
            "input_kind": op["input_kind"],
            "write_point": op["write_point"],
            "input_register_id": op["input_register_id"]}):
        supported = False
    if not point_writable(op["write_point"], writable):
        supported = False
    for step in op["steps"]:
        if step_unsupported(step, screen_path):
            supported = False
        if not point_writable(step["point"], writable):
            supported = False
    op["supported"] = 1 if supported else 0


def widget_operations(screen, widget, writable):
    screen_uuid = screen.get("uuid") or ""
    widget_uuid = widget.get("source_uuid") or ""
    ops = []
    events = {}
    for step in widget.get("control_actions") or []:
        event = step.get("event") or "UI_ACTION_EVENT_CLICK"
        events.setdefault(event, []).append(step)
    if click_wanted(widget) and "UI_ACTION_EVENT_CLICK" not in events:
        events["UI_ACTION_EVENT_CLICK"] = []
    for event, steps in events.items():
        interaction = INTERACTION.get(event)
        if interaction is None:
            raise ValueError("Unknown action event %r" % event)
        if event == "UI_ACTION_EVENT_CLICK" and not click_wanted(widget):
            continue
        if event != "UI_ACTION_EVENT_CLICK" and not steps:
            continue
        op = blank_operation(screen_uuid, widget_uuid, interaction, widget.get("label_zh"))
        fill_widget(op, widget)
        op["steps"] = [copy_step(step, index) for index, step in enumerate(steps)]
        mark_support(op, writable, False)
        ops.append(op)
    if widget.get("input_kind") != "UI_INPUT_NONE":
        op = blank_operation(screen_uuid, widget_uuid, "input", widget.get("label_zh"))
        fill_widget(op, widget)
        mark_support(op, writable, False)
        ops.append(op)
    return ops


def screen_operations(screen, writable):
    grouped = {}
    for step in screen.get("actions") or []:
        # Caller passes already-converted control actions.
        event = step.get("event") or "UI_ACTION_EVENT_SCREEN_ENTER"
        grouped.setdefault(event, []).append(step)
    ops = []
    screen_uuid = screen.get("uuid") or ""
    for event, steps in grouped.items():
        interaction = INTERACTION.get(event)
        if interaction is None:
            raise ValueError("Unknown page action event %r" % event)
        op = blank_operation(screen_uuid, "", interaction, screen.get("name") or "")
        op["steps"] = [copy_step(step, index) for index, step in enumerate(steps)]
        mark_support(op, writable, True)
        ops.append(op)
    return ops


def build_catalog(screens, widgets_by_screen, alarms, writable_points, screen_actions=None):
    """screens: model screens. widgets_by_screen: selected widget dicts, same order.

    screen_actions, when given, is a list of already-converted control-action
    dicts per screen. Otherwise screen['actions'] must already be converted.
    """
    operations = []
    seen = {}
    for index, screen in enumerate(screens):
        widgets = widgets_by_screen[index]
        for widget in widgets:
            if "source_uuid" not in widget:
                raise ValueError("selected widget is missing source_uuid")
            operations.extend(widget_operations(screen, widget, writable_points))
        action_screen = dict(screen)
        if screen_actions is not None:
            action_screen["actions"] = screen_actions[index]
        operations.extend(screen_operations(action_screen, writable_points))
    for op in operations:
        previous = seen.get(op["id"])
        if previous is not None:
            raise ValueError("Duplicate operation id %s" % op["id"])
        seen[op["id"]] = op
    reads = []
    for widgets in widgets_by_screen:
        points = []
        for widget in widgets:
            point = widget.get("read_point") or "UI_POINT_NONE"
            if point != "UI_POINT_NONE" and point not in points:
                points.append(point)
        reads.append(points)
    return {
        "operations": operations,
        "alarms": list(alarms or []),
        "reads": reads,
        "screens": [{"uuid": screen.get("uuid") or "", "name": screen.get("name") or ""}
                    for screen in screens],
    }


def c_string(value):
    value = value or ""
    value = value.replace("\\", "\\\\").replace('"', '\\"')
    value = value.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
    return '"%s"' % value


def emit_catalog(catalog, header_path, source_path):
    operations = catalog["operations"]
    steps = []
    conditions = []
    reads = []
    for op in operations:
        op["step_start"] = len(steps)
        op["step_count"] = len(op["steps"])
        steps.extend(op["steps"])
        op["condition_start"] = len(conditions) if op["conditions"] else 0
        op["condition_count"] = len(op["conditions"])
        conditions.extend(op["conditions"])
    read_ranges = []
    for points in catalog["reads"]:
        read_ranges.append((len(reads), len(points)))
        reads.extend(points)
    header = """#ifndef WASH_CATALOG_DATA_H
#define WASH_CATALOG_DATA_H

#include "business/wash_catalog.h"

extern const wash_catalog_step_t wash_catalog_steps[];
extern const size_t wash_catalog_step_count;
extern const wash_condition_t wash_catalog_conditions[];
extern const size_t wash_catalog_condition_count;
extern const wash_catalog_operation_t wash_catalog_operations[];
extern const size_t wash_catalog_operation_count;
extern const wash_catalog_alarm_t wash_catalog_alarms[];
extern const size_t wash_catalog_alarm_count;
extern const int16_t wash_catalog_read_points[];
extern const size_t wash_catalog_read_point_count;
extern const wash_catalog_screen_t wash_catalog_screens[];
extern const size_t wash_catalog_screen_count;

#endif
"""
    lines = ['#include "business/wash_catalog_data.h"', ""]
    lines.append("const wash_catalog_step_t wash_catalog_steps[] = {")
    for step in steps:
        lines.append(designated([
            ("argument", c_string(step["argument"])),
            ("address", step["address"]), ("address2", step["address2"]),
            ("register_id", step["register_id"]),
            ("register_id2", step["register_id2"]),
            ("value", step["value"]), ("point_id", wash_symbol(step["point"])),
            ("pulse_ms", step["pulse_ms"]), ("kind", wash_symbol(step["kind"])),
            ("event", wash_symbol(step["event"])),
            ("operation", wash_symbol(step["operation"])),
            ("step_index", step["step_index"]),
        ]))
    if not steps:
        lines.append("    {0}")
    lines.extend([
        "};",
        "const size_t wash_catalog_step_count = %s;" % (
            "sizeof(wash_catalog_steps) / sizeof(wash_catalog_steps[0])" if steps else "0"),
        "",
    ])
    lines.append("const wash_condition_t wash_catalog_conditions[] = {")
    for condition in conditions:
        lines.append(designated([
            ("register_id", condition["register_id"]),
            ("address", condition["address"]),
            ("expected_a", condition["expected_a"]),
            ("expected_b", condition["expected_b"]),
            ("source", wash_symbol(condition["source"])),
            ("comparator_a", wash_symbol(condition["comparator_a"])),
            ("comparator_b", wash_symbol(condition["comparator_b"])),
            ("relation", wash_symbol(condition["relation"])),
            ("within_relation", wash_symbol(condition["within_relation"])),
        ]))
    if not conditions:
        lines.append("    {0}")
    lines.extend([
        "};",
        "const size_t wash_catalog_condition_count = %s;" % (
            "sizeof(wash_catalog_conditions) / sizeof(wash_catalog_conditions[0])" if conditions else "0"),
        "",
    ])
    lines.append("const wash_catalog_operation_t wash_catalog_operations[] = {")
    for op in operations:
        lines.append(designated([
            ("id", c_string(op["id"])),
            ("screen_uuid", c_string(op["screen_uuid"])),
            ("widget_uuid", c_string(op["widget_uuid"])),
            ("component_id", c_string(op["component_id"])),
            ("interaction", c_string(op["interaction"])),
            ("label_zh", c_string(op["label_zh"])),
            ("read_point_id", wash_symbol(op["read_point"])),
            ("write_point_id", wash_symbol(op["write_point"])),
            ("supported", op["supported"]),
            ("machine_restricted", op["machine_restricted"]),
            ("widget_kind", wash_symbol(op["widget_kind"])),
            ("input_kind", wash_symbol(op["input_kind"])),
            ("input_min", op["input_min"]), ("input_max", op["input_max"]),
            ("input_has_range", op["input_has_range"]),
            ("input_register_id", op["input_register_id"]),
            ("input_address", op["input_address"]),
            ("required_level", op["required_level"]),
            ("controls_user_level", op["controls_user_level"]),
            ("auto_password_prompt", op["auto_password_prompt"]),
            ("min_press_ms", op["min_press_ms"]),
            ("step_start", op["step_start"]), ("step_count", op["step_count"]),
            ("condition_start", op["condition_start"]),
            ("condition_count", op["condition_count"]),
        ]))
    if not operations:
        lines.append("    {0}")
    lines.extend([
        "};",
        "const size_t wash_catalog_operation_count = %s;" % (
            "sizeof(wash_catalog_operations) / sizeof(wash_catalog_operations[0])" if operations else "0"),
        "",
    ])
    lines.append("const wash_catalog_alarm_t wash_catalog_alarms[] = {")
    for alarm in catalog["alarms"]:
        area = "MB_AREA_COIL" if alarm["area"] == "0X" else "MB_AREA_HOLDING"
        lines.append(designated([
            ("logical_addr", c_string(alarm["logical_addr"])),
            ("text_zh", c_string(alarm["text_zh"])),
            ("text_en", c_string(alarm["text_en"])),
            ("text_es", c_string(alarm["text_es"])),
            ("main_addr", alarm["main_addr"]),
            ("trigger_value", alarm["trigger_value"]),
            ("source_duration", alarm["source_duration"]),
            ("station", alarm["station"]), ("area", area),
            ("buzzer", 1 if alarm["buzzer"] else 0),
        ]))
    if not catalog["alarms"]:
        lines.append("    {0}")
    lines.extend([
        "};",
        "const size_t wash_catalog_alarm_count = %s;" % (
            "sizeof(wash_catalog_alarms) / sizeof(wash_catalog_alarms[0])" if catalog["alarms"] else "0"),
        "",
    ])
    lines.append("const int16_t wash_catalog_read_points[] = {")
    for point in reads:
        lines.append("    %s," % wash_symbol(point))
    if not reads:
        lines.append("    0")
    lines.extend([
        "};",
        "const size_t wash_catalog_read_point_count = %s;" % (
            "sizeof(wash_catalog_read_points) / sizeof(wash_catalog_read_points[0])" if reads else "0"),
        "",
    ])
    lines.append("const wash_catalog_screen_t wash_catalog_screens[] = {")
    for index, screen in enumerate(catalog["screens"]):
        start, count = read_ranges[index]
        lines.append(designated([
            ("uuid", c_string(screen["uuid"])),
            ("name", c_string(screen["name"])),
            ("read_start", start), ("read_count", count),
        ]))
    if not catalog["screens"]:
        lines.append("    {0}")
    lines.extend([
        "};",
        "const size_t wash_catalog_screen_count = %s;" % (
            "sizeof(wash_catalog_screens) / sizeof(wash_catalog_screens[0])" if catalog["screens"] else "0"),
        "",
    ])
    parent_header = os.path.dirname(os.path.abspath(header_path))
    parent_source = os.path.dirname(os.path.abspath(source_path))
    if parent_header and not os.path.isdir(parent_header):
        os.makedirs(parent_header)
    if parent_source and not os.path.isdir(parent_source):
        os.makedirs(parent_source)
    with open(header_path, "w", encoding="utf-8") as stream:
        stream.write(header)
    with open(source_path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    return len(operations)


def default_catalog_paths(header_path):
    parent = os.path.dirname(os.path.abspath(header_path))
    if os.path.basename(parent) == "ui":
        business = os.path.join(os.path.dirname(parent), "business")
        return (os.path.join(business, "wash_catalog_data.h"),
                os.path.join(business, "wash_catalog_data.c"))
    stem = os.path.splitext(os.path.basename(header_path))[0]
    return (os.path.join(parent, stem + "_catalog.h"),
            os.path.join(parent, stem + "_catalog.c"))

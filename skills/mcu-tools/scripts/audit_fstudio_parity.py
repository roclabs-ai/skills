#!/usr/bin/env python3
"""Audit LVGL migration coverage against the 2025-12-12 FStudio baseline."""

from __future__ import print_function

import argparse
import collections
import csv
import json
import os
import sys


from product_profile import ROOT
import product_profile
import generate_lvgl_screens as generator
import generate_modbus_map as map_generator




def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile")
    parser.add_argument("--model")
    parser.add_argument("--bindings")
    parser.add_argument("--project")
    parser.add_argument("--map-csv")
    parser.add_argument("--approvals-csv")
    parser.add_argument("--write-review-points")
    parser.add_argument("--strict", action="store_true",
                        help="fail until every source object/navigation/action is represented")
    args = parser.parse_args()
    config = product_profile.load(path=args.profile)
    for field, key in (("model", "model"), ("bindings", "bindings"), ("project", "project"),
                       ("map_csv", "map_csv"), ("approvals_csv", "approvals_csv"),
                       ("write_review_points", "write_review")):
        if getattr(args, field) is None:
            setattr(args, field, os.path.join(ROOT, config["paths"][key]))
    args.baseline = config["inventory"]["baseline"]
    args.excluded_screens = product_profile.excluded_screen_uuids(config)
    return args


def load_audit_model(args):
    """Strict mode re-extracts the source, then drops screens the product excludes.

    Comparing the raw extract to the product baseline false-reports the removed
    pages. Excluded screens must still be present in the source project.
    """
    if not args.strict:
        with open(args.model, "r", encoding="utf-8") as stream:
            return json.load(stream)
    import shutil
    import subprocess
    import tempfile
    temp = tempfile.mkdtemp(prefix="wash-strict-")
    try:
        model_path = os.path.join(temp, "screens.json")
        script = os.path.join(os.path.dirname(os.path.realpath(__file__)),
                              "extract_fstudio_screens.py")
        subprocess.check_call([
            sys.executable, script, args.project, "--output", model_path,
            "--markdown", os.path.join(temp, "screens.md")])
        with open(model_path, "r", encoding="utf-8") as stream:
            extracted = json.load(stream)
    finally:
        shutil.rmtree(temp)
    present = set(screen.get("uuid") for screen in extracted.get("screens", []))
    missing = [ident for ident in args.excluded_screens if ident not in present]
    if missing:
        raise ValueError("Excluded screen missing from source project: " +
                         ", ".join(missing))
    return product_profile.filter_model(extracted, args.excluded_screens)


def main():
    args = parse_args()
    baseline = args.baseline
    try:
        model = load_audit_model(args)
    except ValueError as error:
        print(str(error))
        return 1
    with open(args.bindings, "r", encoding="utf-8") as stream:
        binding_payload = json.load(stream)
    with open(args.map_csv, "r", encoding="utf-8", newline="") as stream:
        map_rows = list(csv.DictReader(stream))
    approvals = map_generator.load_write_approvals(args.approvals_csv)
    review_hashes = map_generator.load_review_hashes(args.write_review_points)
    map_generator.validate_rows(map_rows, approvals, review_hashes)
    evidence_approved_points = set(
        point_id for point_id, approval in approvals.items()
        if approval.get("approved") == "1" and
        review_hashes.get(point_id) == approval.get("control_set_sha256")
    )
    runtime_write_points = set(
        row["point_id"] for row in map_rows
        if row.get("access") in ("write", "readwrite")
    )

    screens = model["screens"]
    known = dict(
        (screen["uuid"],
         (screen["name"],
          generator.ENGLISH_TITLES.get(screen["name"], screen["name"]),
          generator.SPANISH_TITLES.get(screen["name"], screen["name"])))
        for screen in screens
    )
    binding_index = generator.load_binding_index(args.bindings)
    generated_widgets = []
    for screen in screens:
        generated_widgets.extend(generator.selected_widgets(screen, known, binding_index))

    source_widgets = [widget for screen in screens for widget in screen["widgets"]]
    source_actions = [
        action
        for widget in source_widgets
        for action in widget.get("actions", [])
    ] + [
        action
        for screen in screens
        for action in screen.get("actions", [])
    ]
    generated_control_actions = [
        action
        for widget in generated_widgets
        for action in widget.get("control_actions", [])
    ] + [
        generator.control_action_for(action, known)
        for screen in screens
        for action in screen.get("actions", [])
    ]
    generated_control_kinds = collections.Counter(
        action["kind"] for action in generated_control_actions
    )
    source_conditions = [
        condition
        for widget in source_widgets
        for condition in widget.get("conditions", [])
    ]
    generated_conditions = [
        condition
        for widget in generated_widgets
        for condition in widget.get("conditions", [])
    ]
    source_window_actions = [action for action in source_actions if action.get("Window")]
    source_window_kinds = collections.Counter()
    for action in source_window_actions:
        function = action.get("FuncType", "")
        if function == "Close":
            source_window_kinds["close"] += 1
        elif function == "ControlBar":
            source_window_kinds["control_bar"] += 1
        else:
            source_window_kinds["navigate_popup"] += 1
    generated_window_kinds = collections.Counter()
    for widget in generated_widgets:
        if widget["action"] == "UI_ACTION_CLOSE":
            generated_window_kinds["close"] += 1
        elif widget["action"] == "UI_ACTION_CONTROL_BAR":
            generated_window_kinds["control_bar"] += 1
        elif widget["action"] in ("UI_ACTION_NAVIGATE", "UI_ACTION_POPUP"):
            generated_window_kinds["navigate_popup"] += 1
    alarms = generator.alarm_records(args.project)

    point_usage = collections.Counter(
        point["usage"] for point in binding_payload.get("points", [])
    )
    direct_languages = collections.Counter()
    for widget in source_widgets:
        for language, values in widget.get("texts", {}).items():
            if values:
                direct_languages[language] += 1

    def meaningful_text(widget, language):
        return any(value.strip() not in ("", "-", "—")
                   for value in widget.get("texts", {}).get(language, []))

    missing_english = sum(meaningful_text(widget, "1") and
                          not meaningful_text(widget, "2") for widget in source_widgets)
    missing_spanish = sum(meaningful_text(widget, "1") and
                          not meaningful_text(widget, "3") for widget in source_widgets)

    structural_types = collections.Counter(
        widget["type"] for widget in source_widgets
        if widget["type"] not in ("SwitchInfo", "NumericCharInfo", "StaticTextInfo")
    )
    source_action_types = collections.Counter(
        action.get("type", "") for action in source_actions
    )

    print("FStudio parity audit")
    print("  screens:              %d / %d" % (len(screens), baseline["screens"]))
    print("  excluded screens:     %d (source only; not compared to the product baseline)" %
          len(args.excluded_screens))
    print("  source widgets:       %d" % len(source_widgets))
    print("  generated widgets:    %d" % len(generated_widgets))
    print("  structural gap:       %d" % (len(source_widgets) - len(generated_widgets)))
    print("  window actions:       %d / %d %r" %
          (sum(generated_window_kinds.values()), len(source_window_actions),
           dict(generated_window_kinds)))
    print("  bound widget keys:    %d" % len(binding_index))
    print("  read-bound widgets:   %d" % sum(
        widget["read_point"] != "UI_POINT_NONE" for widget in generated_widgets))
    write_bound_count = sum(widget["write_point"] != "UI_POINT_NONE"
                            for widget in generated_widgets)
    runtime_control_count = sum(
        widget["write_point"] in runtime_write_points and
        widget["input_kind"] != "UI_INPUT_TEXT"
        for widget in generated_widgets)
    print("  write-bound widgets:  %d (runtime-enabled controls: %d; review-evidence points: %d)" %
          (write_bound_count, runtime_control_count, len(evidence_approved_points)))
    binding_occurrences = binding_payload.get("occurrences", [])
    effective_occurrences = sum(item.get("active", True) for item in binding_occurrences)
    print("  Modbus references:    %d / %d populated; %d / %d effective" %
          (len(binding_occurrences), baseline["populated_references"], effective_occurrences, baseline["effective_references"]))
    print("  Modbus points:        %d / %d %r" %
          (len(binding_payload.get("points", [])), baseline["points"], dict(point_usage)))
    print("  alarms:               %d / %d (%s..%s), history limit=%d" %
          (len(alarms), baseline["alarms"], alarms[0]["logical_addr"], alarms[-1]["logical_addr"],
           generator.alarm_history_limit(args.project)))
    print("  direct text widgets:  zh=%d en=%d es=%d; source gaps en=%d es=%d" %
          (direct_languages["1"], direct_languages["2"], direct_languages["3"],
           missing_english, missing_spanish))
    print("  represented structural types:     %r" % dict(structural_types))
    print("  executable actions:  %d / %d %r" %
          (len(generated_control_actions), len(source_actions), dict(generated_control_kinds)))
    print("  source action types:               %r" % dict(source_action_types))
    condition_sources = collections.Counter(condition["source"]
                                            for condition in generated_conditions)
    print("  enable conditions:  %d / %d on %d widgets %r" %
          (len(generated_conditions), len(source_conditions),
           sum(bool(widget.get("conditions")) for widget in source_widgets),
           dict(condition_sources)))
    native_inputs = sum(widget["input_kind"] != "UI_INPUT_NONE"
                        for widget in generated_widgets)
    keyboard_actions = generated_control_kinds.get("UI_CONTROL_ACTION_KEYBOARD", 0)
    long_press_controls = sum(widget["min_press_ms"] > 0 for widget in generated_widgets)
    alarm_view_modes = collections.Counter(
        widget["alarm_view_mode"] for widget in generated_widgets
        if widget["alarm_view_mode"] != "UI_ALARM_VIEW_NONE"
    )
    print("  native input controls: %d; replaced keyboard actions: %d; long-press: %d" %
          (native_inputs, keyboard_actions, long_press_controls))
    print("  alarm view modes:     %r" % dict(alarm_view_modes))

    strict_gaps = []
    if len(screens) != baseline["screens"]:
        strict_gaps.append("screen count")
    if len(generated_widgets) != len(source_widgets):
        strict_gaps.append("widget structure")
    if generated_window_kinds != source_window_kinds:
        strict_gaps.append("window actions")
    if (len(generated_control_actions) != len(source_actions) or
            generated_control_kinds.get("UI_CONTROL_ACTION_NONE", 0) != 0):
        strict_gaps.append("action representation")
    if len(generated_conditions) != len(source_conditions):
        strict_gaps.append("enable conditions")
    unsupported_write_controls = sum(
        widget["write_point"] != "UI_POINT_NONE" and
        (widget["write_point"] not in runtime_write_points or
         widget["input_kind"] == "UI_INPUT_TEXT")
        for widget in generated_widgets)
    disabled_actions = sum(generated_control_kinds.get(kind, 0) for kind in (
        "UI_CONTROL_ACTION_FLINK_BIT", "UI_CONTROL_ACTION_FLINK_WORD",
        "UI_CONTROL_ACTION_DATA_TRANSFER", "UI_CONTROL_ACTION_SYSTEM",
    ))
    disabled_inputs = sum(product_profile.disabled_input(widget) for widget in generated_widgets)
    if unsupported_write_controls or disabled_actions or disabled_inputs:
        strict_gaps.append(
            "%d unsupported write controls + %d currently disabled actions (pending) + "
            "%d currently disabled input controls (pending)" %
            (unsupported_write_controls, disabled_actions, disabled_inputs))
    if len(binding_occurrences) != baseline["populated_references"] or effective_occurrences != baseline["effective_references"]:
        strict_gaps.append("Modbus reference effectiveness")
    if len(alarms) != baseline["alarms"] or generator.alarm_history_limit(args.project) != baseline["history_limit"]:
        strict_gaps.append("alarms")

    if strict_gaps:
        print("  strict parity:         NOT COMPLETE (%s)" % ", ".join(strict_gaps))
        return 1 if args.strict else 0
    print("  strict parity:         COMPLETE")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Regression tests for the default-deny Modbus write-control review report."""

from __future__ import print_function

import collections
import csv
import json
import os
import shutil
import sys
import tempfile


from project_test_paths import ROOT

import generate_lvgl_screens as screen_generator
import generate_modbus_write_review as review_generator


MODEL = os.path.join(ROOT, "outputs", "fstudio-screen-model", "screens.json")
BINDINGS = os.path.join(
    ROOT, "outputs", "modbus-points-20251212", "2代主控-20251212-Modbus点位明细.json"
)
MAP = os.path.join(ROOT, "config", "modbus-map.csv")
GENERATED_CONTROLS = os.path.join(ROOT, "outputs", "modbus-write-review", "controls.csv")
GENERATED_POINTS = os.path.join(ROOT, "outputs", "modbus-write-review", "points.csv")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    with open(MODEL, "r", encoding="utf-8") as stream:
        model = json.load(stream)
    with open(MAP, "r", encoding="utf-8", newline="") as stream:
        map_rows = list(csv.DictReader(stream))
    bindings = screen_generator.load_binding_index(BINDINGS)
    rows = review_generator.build_rows(model, bindings, map_rows)
    point_rows = review_generator.build_point_rows(rows)

    require(len(rows) == 124, "expected 124 effective write controls")
    require(len(set(row["point_id"] for row in rows)) == 96 and len(point_rows) == 96,
            "all 96 candidate write points must have review controls")
    require(all(len(row["control_set_sha256"]) == 64 for row in point_rows),
            "point review rows must carry a stable control-set SHA-256")
    changed_controls = [dict(row) for row in rows]
    changed_controls[0]["required_level"] = "4"
    changed_points = review_generator.build_point_rows(changed_controls)
    original_hash = next(row["control_set_sha256"] for row in point_rows
                         if row["point_id"] == changed_controls[0]["point_id"])
    changed_hash = next(row["control_set_sha256"] for row in changed_points
                        if row["point_id"] == changed_controls[0]["point_id"])
    require(original_hash != changed_hash,
            "permission semantic changes must invalidate point review evidence")
    point_0x10 = next(row for row in point_rows if row["logical_addr"] == "0X10")
    require(point_0x10["control_count"] == "4" and
            point_0x10["source_operations"] == "off;on",
            "0X10 point summary lost its four ON/OFF controls")
    require(collections.Counter(row["control_kind"] for row in rows) == {
        "bit-action": 92,
        "bit-notification": 4,
        "numeric-input": 26,
        "text-input": 2,
    }, "write-control classification changed")
    require(collections.Counter(row["source_operation"] for row in rows) == {
        "on": 88,
        "reset": 6,
        "off": 2,
        "numeric-write": 26,
        "text-write": 2,
    }, "source write-operation inventory changed")
    require(collections.Counter(row["overall_status"] for row in rows) == {
                "enabled": 122, "unsupported": 2
            } and all(row["map_confirmed"] == "0" and row["write_enabled"] == "0"
                      for row in rows),
            "runtime support must follow point type instead of legacy approval flags")

    notice_rows = [row for row in rows if row["logical_addr"] == "0X10"]
    require(len(notice_rows) == 4 and
            [(row["screen_zh"], row["source_operation"]) for row in notice_rows] == [
                ("主界面", "on"), ("养护设定", "off"),
                ("参数设定", "on"), ("顶刷参数设置", "off"),
            ], "0X10 settings-mode enter/leave notifications changed")
    stale_keys = set(("参数设定", value) for value in ("5", "12", "13"))
    stale_keys.add(("顶刷退出距离", "2"))
    require(not any((row["screen_zh"], row["component_id"]) in stale_keys and
                    row["logical_addr"] == "0X10" for row in rows),
            "disabled notification address templates leaked into the review")

    default_rows = [row for row in rows if row["source_default_operation"] == "1"]
    require(len(default_rows) == 88 and
            all("source-default-operation" in row["required_reviews"]
                for row in default_rows),
            "implicit FStudio ON semantics must remain an explicit review item")
    text_rows = [row for row in rows if row["control_kind"] == "text-input"]
    require(len(text_rows) == 2 and
            all("text-register-packing" in row["required_reviews"] and
                "text-length-and-span" in row["required_reviews"]
                for row in text_rows),
            "text writes must retain packing and span review gates")
    wide_rows = [row for row in rows if row["data_type"] in ("u32", "s32")]
    require(len(wide_rows) == 1 and
            "register-word-order" in wide_rows[0]["required_reviews"],
            "32-bit write review lost the mandatory word-order gate")

    with open(GENERATED_CONTROLS, "r", encoding="utf-8", newline="") as stream:
        checked_controls = list(csv.DictReader(stream))
    with open(GENERATED_POINTS, "r", encoding="utf-8", newline="") as stream:
        checked_points = list(csv.DictReader(stream))
    require(checked_controls == rows and checked_points == point_rows,
            "checked-in write-review outputs are stale; run make modbus-write-review")

    temp_dir = tempfile.mkdtemp(prefix="modbus-write-review-test-")
    try:
        csv_path = os.path.join(temp_dir, "controls.csv")
        points_path = os.path.join(temp_dir, "points.csv")
        markdown_path = os.path.join(temp_dir, "summary.md")
        review_generator.write_csv(csv_path, rows)
        review_generator.write_csv(points_path, point_rows, review_generator.POINT_FIELDS)
        review_generator.write_markdown(markdown_path, rows)
        with open(csv_path, "r", encoding="utf-8", newline="") as stream:
            written_rows = list(csv.DictReader(stream))
        require(len(written_rows) == 124, "review CSV row count changed during write")
        with open(points_path, "r", encoding="utf-8", newline="") as stream:
            written_points = list(csv.DictReader(stream))
        require(len(written_points) == 96, "point review CSV row count changed during write")
        with open(markdown_path, "r", encoding="utf-8") as stream:
            markdown = stream.read()
        require("Runtime-enabled controls: **122**" in markdown and
                "does not act as a global runtime whitelist" in markdown,
                "review summary lost the point-policy runtime rule")
    finally:
        shutil.rmtree(temp_dir)

    print("all Modbus write-review generation tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

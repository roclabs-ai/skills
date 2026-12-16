#!/usr/bin/env python3
"""Regression tests for the frozen Modbus map generation workflow."""

from __future__ import print_function

import csv
import os
import shutil
import subprocess
import sys
import tempfile


from project_test_paths import ROOT, TOOLS
SCRIPT = os.path.join(TOOLS, "generate_modbus_map.py")
SOURCE_MAP = os.path.join(ROOT, "config", "modbus-map.csv")
SOURCE_REVIEW_POINTS = os.path.join(ROOT, "outputs", "modbus-write-review", "points.csv")
APPROVAL_FIELDS = [
    "point_id", "control_set_sha256", "protocol_evidence", "bench_evidence",
    "reviewer", "review_date", "approved",
]


def main():
    temp_dir = tempfile.mkdtemp(prefix="modbus-map-test-")
    try:
        map_path = os.path.join(temp_dir, "modbus-map.csv")
        header_path = os.path.join(temp_dir, "modbus_points.h")
        source_path = os.path.join(temp_dir, "modbus_points.c")
        approvals_path = os.path.join(temp_dir, "write-approvals.csv")
        review_points_path = os.path.join(temp_dir, "review-points.csv")
        shutil.copyfile(SOURCE_MAP, map_path)
        shutil.copyfile(SOURCE_REVIEW_POINTS, review_points_path)
        with open(approvals_path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=APPROVAL_FIELDS)
            writer.writeheader()

        common_args = [
            sys.executable, SCRIPT, "--map-csv", map_path,
            "--approvals-csv", approvals_path,
            "--write-review-points", review_points_path,
            "--header", header_path, "--source", source_path,
        ]

        with open(map_path, "r", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
            fields = list(rows[0].keys())

        write_rows = [row for row in rows if row["access"] == "write"]
        if len(write_rows) != 96:
            raise AssertionError("expected 96 write-only points")
        if any(row["read_fc"] != "0" for row in write_rows):
            raise AssertionError("write-only points must not be polled")
        numeric_write = next(row for row in rows if row["logical_addr"] == "4X58")
        if numeric_write["access"] != "write" or numeric_write["write_fc"] != "6":
            raise AssertionError("4X58 numeric write semantics were lost")
        signed_write = next(row for row in rows if row["logical_addr"] == "4X57")
        if (signed_write["data_type"] != "s16" or
                signed_write["min_value"] != "-20" or signed_write["max_value"] != "20"):
            raise AssertionError("4X57 signed/limit metadata was lost")
        scaled_write = next(row for row in rows if row["logical_addr"] == "4X38")
        if (scaled_write["data_type"] != "s16" or scaled_write["scale"] != "0.1" or
                scaled_write["min_value"] != "7" or scaled_write["max_value"] != "15"):
            raise AssertionError("4X38 scale/limit metadata was lost")
        uint32_read = next(row for row in rows if row["logical_addr"] == "4X211")
        if uint32_read["data_type"] != "u32" or uint32_read["poll_group"] != "normal":
            raise AssertionError("4X211 UInt32/capture poll metadata was lost")
        uint32_write = next(row for row in rows if row["logical_addr"] == "4X21")
        if (uint32_write["data_type"] != "u32" or
                uint32_write["byte_order"] != "low_word_first" or
                uint32_write["write_fc"] != "16"):
            raise AssertionError("4X21 UInt32 FC16/word-order metadata was lost")

        write_row = write_rows[0]
        write_row["write_enabled"] = "1"
        with open(map_path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        if subprocess.call(common_args, cwd=ROOT, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL) == 0:
            raise AssertionError("unconfirmed write-enabled point was accepted")

        write_row["confirmed"] = "1"
        with open(map_path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        if subprocess.call(common_args, cwd=ROOT, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL) == 0:
            raise AssertionError("confirmed write without bench evidence was accepted")

        with open(review_points_path, "r", encoding="utf-8", newline="") as handle:
            review_rows = list(csv.DictReader(handle))
        digest = next(row["control_set_sha256"] for row in review_rows
                      if row["point_id"] == write_row["point_id"])
        approval = {
            "point_id": write_row["point_id"],
            "control_set_sha256": "0" * 64,
            "protocol_evidence": "capture:test",
            "bench_evidence": "fixture:no-actuator",
            "reviewer": "unit-test",
            "review_date": "2025-12-12",
            "approved": "1",
        }
        with open(approvals_path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=APPROVAL_FIELDS)
            writer.writeheader()
            writer.writerow(approval)
        if subprocess.call(common_args, cwd=ROOT, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL) == 0:
            raise AssertionError("stale control-set approval hash was accepted")
        approval["control_set_sha256"] = digest
        with open(approvals_path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=APPROVAL_FIELDS)
            writer.writeheader()
            writer.writerow(approval)

        with open(map_path, "rb") as handle:
            before = handle.read()

        subprocess.check_call(common_args, cwd=ROOT)

        with open(map_path, "rb") as handle:
            after = handle.read()
        if after != before:
            raise AssertionError("code generation modified the frozen map")

        with open(source_path, "r", encoding="utf-8") as handle:
            generated = handle.read()
        block_start = generated.find("        .id = %s,\n" % write_row["point_id"])
        if block_start < 0:
            raise AssertionError("approved point missing from generated source")
        block_end = generated.find("    },", block_start)
        block = generated[block_start:block_end]
        if ".write_enabled = 1," not in block or ".confirmed = 1," not in block:
            raise AssertionError("generated source lost write approval fields")

        print("all Modbus map generation tests passed")
        return 0
    finally:
        shutil.rmtree(temp_dir)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Regression tests for FStudio Modbus extraction semantics."""

from __future__ import print_function

import collections
import os
from pathlib import Path
import sys


from project_test_paths import ROOT, profile_path

import extract_fstudio_modbus as extractor


PROJECT = Path(profile_path("project"))


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    connection = extractor.find_com1_modbus(PROJECT / "HMI" / "System" / "ConnectInfo.cfg")
    occurrences, parsed_files, failed_files = extractor.scan_project(PROJECT, connection)
    points = extractor.aggregate_points(occurrences, connection)

    require(parsed_files == 203 and not failed_files,
            "all 203 source XML files must parse")
    require(len(occurrences) == 346, "expected 346 populated source Modbus references")
    effective = [item for item in occurrences if item.get("active", True)]
    inactive = [item for item in occurrences if not item.get("active", True)]
    require(len(effective) == 342 and len(inactive) == 4,
            "expected 342 effective bindings and 4 disabled notification templates")
    require(len(points) == 286, "expected 286 unique Modbus points")

    occurrence_usage = collections.Counter(item["usage"] for item in occurrences)
    require(occurrence_usage == {"读取": 167, "写入": 128, "报警读取": 51},
            "raw reference classification changed: %r" % occurrence_usage)
    effective_usage = collections.Counter(item["usage"] for item in effective)
    require(effective_usage == {"读取": 167, "写入": 124, "报警读取": 51},
            "effective binding classification changed: %r" % effective_usage)
    require(all(item["node_type"] == "BeforeBitAddress" and
                item["address"] == "0X10" for item in inactive),
            "only disabled 0X10 before-notification templates may be inactive")

    point_usage = collections.Counter(item["usage"] for item in points)
    require(point_usage == {"读取": 139, "写入": 96, "报警读取": 51},
            "point usage classification changed: %r" % point_usage)

    numeric_writes = [
        item for item in occurrences
        if item["component_type"] == "数值/字符" and
        item["context"].startswith("WriteAddress/")
    ]
    require(len(numeric_writes) == 28,
            "all 28 NumericCharInfo WriteAddress bindings must be writes")
    require(all(item["usage"] == "写入" for item in numeric_writes),
            "NumericCharInfo WriteAddress was misclassified as a read")
    require(any(item["address"] == "4X58" for item in numeric_writes),
            "known 4X58 numeric write binding is missing")
    by_address = dict((item["address"], item) for item in points)
    require(by_address["4X211"]["data_types"] == "UInt32",
            "4X211 UInt32 type was not extracted")
    require(by_address["4X57"]["data_types"] == "Int16" and
            by_address["4X57"]["min_value"] == "-20" and
            by_address["4X57"]["max_value"] == "20",
            "4X57 signed limits were not extracted")
    require(by_address["4X38"]["decimal_places"] == "1" and
            by_address["4X38"]["min_value"] == "7" and
            by_address["4X38"]["max_value"] == "15",
            "4X38 decimal scale/limits were not extracted")

    print("all FStudio Modbus extraction tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

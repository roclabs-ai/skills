#!/usr/bin/env python3
"""Extract effective Modbus bindings from a Flexem FStudio project.

The FStudio 2.x project format stores addresses in two forms:

1. Normal address objects with an ``Abbreviation`` such as ``4X262``.
2. Legacy graphic ``Raw`` objects, where ``RegisterId`` and ``MainAddress``
   must be combined to reconstruct the logical address.

This script intentionally filters by the COM1 Modbus device UUID so local
HMI registers (RW/LW/SRW/SRB/LB) and unused address templates are excluded.
"""

from __future__ import print_function

import argparse
import collections
import csv
import json
import os
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET


XML_SUFFIXES = {".wcfg", ".cfg", ".xml", ".fsprj", ".sscfg", ".fsvg"}
ADDRESS_RE = re.compile(r"^(0X|1X|3X|4X)(\d+)(?:[.~](\d+))?$")
PREFIX_ORDER = {"0X": 0, "1X": 1, "3X": 2, "4X": 3}

# FStudio 2.x register identifiers observed in this project family.
RAW_REGISTER_MAP = {
    "0": "0X",
    "65540": "4X",
}


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def xsi_type(element):
    for key, value in element.attrib.items():
        if local_name(key) == "type":
            return value
    return local_name(element.tag)


def child_text(element, name):
    for child in element:
        if local_name(child.tag) == name:
            return (child.text or "").strip()
    return ""


def descendant_text(element, name):
    for child in element.iter():
        if local_name(child.tag) == name:
            return (child.text or "").strip()
    return ""


def address_key(address):
    match = ADDRESS_RE.match(address)
    if not match:
        return (99, 0, address)
    return (
        PREFIX_ORDER.get(match.group(1), 99),
        int(match.group(2)),
        int(match.group(3) or 0),
    )


def ensure_parent(path):
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)


def find_com1_modbus(connect_path):
    root = ET.parse(str(connect_path)).getroot()
    selected = None
    for element in root.iter():
        if local_name(element.tag) != "PortInfo":
            continue
        if child_text(element, "PortName") != "COM1":
            continue
        if child_text(element, "PLCName") != "Modbus RTU":
            continue
        selected = element
        break

    if selected is None:
        raise RuntimeError("COM1 Modbus RTU configuration was not found")

    return {
        "device_id": child_text(selected, "DeviceId"),
        "device_alias": child_text(selected, "DeviceAlias"),
        "port": child_text(selected, "PortName"),
        "protocol": child_text(selected, "PLCName"),
        "baud": int(child_text(selected, "Baud") or 0),
        "data_bits": int(child_text(selected, "DataBits") or 0),
        "stop_bits": int(child_text(selected, "StopBits") or 0),
        "parity": descendant_text(root, "Parity") or "Unknown",
        "station": int(child_text(selected, "DefaultStation") or 1),
        "base_address_no": int(child_text(selected, "BaseAddressNo") or 0),
        "has_base_address": child_text(selected, "HasBaseAddress").lower() == "true",
    }


def effective_address(element):
    abbreviation = child_text(element, "Abbreviation")
    match = ADDRESS_RE.match(abbreviation)
    if match:
        return abbreviation, match.group(1), int(match.group(2))

    if local_name(element.tag) != "Raw":
        return None

    main_address = child_text(element, "MainAddress")
    prefix = RAW_REGISTER_MAP.get(child_text(element, "RegisterId"))
    if not main_address or not prefix:
        return None
    try:
        main_number = int(main_address)
    except ValueError:
        return None
    return prefix + str(main_number), prefix, main_number


def ancestor_chain(element, parents, limit=12):
    chain = []
    current = element
    for _ in range(limit):
        current = parents.get(current)
        if current is None:
            break
        chain.append(current)
    return chain


def nearest_value(element, chain, name):
    value = child_text(element, name)
    if value:
        return value
    for ancestor in chain:
        value = child_text(ancestor, name)
        if value:
            return value
    return ""


def find_component(chain):
    for ancestor in chain:
        tag = local_name(ancestor.tag)
        if tag == "GraphicsBase":
            return {
                "type": child_text(ancestor, "GraphicsName") or tag,
                "id": child_text(ancestor, "ComponentId")
                or child_text(ancestor, "UniqueId"),
                "comment": child_text(ancestor, "Comment"),
            }

    for ancestor in chain:
        tag = local_name(ancestor.tag)
        if tag in ("HMIWindowInfo", "Graphicses"):
            continue
        if tag.endswith("Info") or tag.endswith("Action"):
            return {
                "type": tag,
                "id": child_text(ancestor, "ComponentId")
                or child_text(ancestor, "Id")
                or child_text(ancestor, "UniqueId"),
                "comment": child_text(ancestor, "Comment")
                or child_text(ancestor, "Description"),
            }

    return {"type": local_name(chain[0].tag) if chain else "", "id": "", "comment": ""}


def find_numeric_limits(chain):
    for ancestor in chain:
        if local_name(ancestor.tag) != "GraphicsBase" or xsi_type(ancestor) != "NumericCharInfo":
            continue
        for item in ancestor.iter():
            if local_name(item.tag) != "NumericLimit":
                continue
            minimum = ""
            maximum = ""
            for limit in item:
                name = local_name(limit.tag)
                if name == "MinLimit":
                    minimum = descendant_text(limit, "Constant")
                elif name == "MaxLimit":
                    maximum = descendant_text(limit, "Constant")
            decimal_places = descendant_text(ancestor, "DecimalValue") or "0"
            return minimum, maximum, decimal_places
    return "", "", "0"


def find_alarm(chain):
    for ancestor in chain:
        if local_name(ancestor.tag) == "AlertAndEventItem":
            labels = {"1": "", "2": "", "3": ""}
            for label in ancestor.iter():
                if local_name(label.tag) != "LableTextInfo":
                    continue
                key = child_text(label, "Key")
                if key in labels:
                    labels[key] = child_text(label, "Value")
            return {
                "zh": labels["1"],
                "en": labels["2"],
                "es": labels["3"],
                "duration": child_text(ancestor, "Duration"),
                "buzzer": child_text(ancestor, "IsBuzzer"),
                "id": child_text(ancestor, "Id"),
            }
    return None


NOTICE_ENABLE_FIELDS = {
    "BeforeBitAddress": "IsNoticeBitAddressBefore",
    "AfterBitAddress": "IsNoticeBitAddressAfter",
    "BeforeWordAddress": "IsNoticeWordAddressBefore",
    "AfterWordAddress": "IsNoticeWordAddressAfter",
}


def occurrence_is_active(element, chain):
    """Reject populated-but-disabled control-notification address templates."""
    enable_field = NOTICE_ENABLE_FIELDS.get(local_name(element.tag))
    if enable_field is None:
        return True
    for ancestor in chain:
        if local_name(ancestor.tag) == "ControlSettingsProperty":
            return child_text(ancestor, enable_field).lower() == "true"
    return True


def classify_usage(node_name, chain_names, alarm):
    if alarm is not None:
        return "报警读取"
    joined = "/".join(chain_names)
    if (
        "SwitchAction" in joined
        or "ActionList" in joined
        or "WriteAddress" in chain_names
        or node_name in ("BeforeBitAddress", "AfterBitAddress",
                         "BeforeWordAddress", "AfterWordAddress")
    ):
        return "写入"
    return "读取"


def scan_project(project_dir, connection):
    occurrences = []
    parsed_files = 0
    failed_files = []

    candidates = []
    for path in project_dir.rglob("*"):
        if path.is_file() and path.suffix.lower() in XML_SUFFIXES:
            candidates.append(path)

    for path in sorted(candidates):
        try:
            root = ET.parse(str(path)).getroot()
            parsed_files += 1
        except Exception as exc:
            failed_files.append({"file": str(path.relative_to(project_dir)), "error": str(exc)})
            continue

        parents = {child: parent for parent in root.iter() for child in parent}
        screen = child_text(root, "Name") if local_name(root.tag) == "HMIWindowInfo" else ""

        for element in root.iter():
            if child_text(element, "DeviceId") != connection["device_id"]:
                continue
            address_info = effective_address(element)
            if address_info is None:
                continue

            address, prefix, main_address = address_info
            chain = ancestor_chain(element, parents)
            chain_names = [local_name(item.tag) for item in chain]
            component = find_component(chain)
            alarm = find_alarm(chain)
            node_name = local_name(element.tag)
            station_text = child_text(element, "StationNO") or child_text(element, "StationNo")
            station = int(station_text or connection["station"])
            address_width = (
                child_text(element, "AddressWidth")
                or child_text(element, "AddressType")
                or ("Bit" if prefix in ("0X", "1X") else "Word")
            )
            minimum, maximum, decimal_places = find_numeric_limits(chain)

            occurrences.append(
                {
                    "station": station,
                    "address_space": prefix,
                    "address": address,
                    "main_address": main_address,
                    "pdu_offset_candidate": main_address - connection["base_address_no"],
                    "address_width": address_width,
                    "data_type": nearest_value(element, chain, "DataType"),
                    "min_value": minimum,
                    "max_value": maximum,
                    "decimal_places": decimal_places,
                    "active": occurrence_is_active(element, chain),
                    "usage": classify_usage(node_name, chain_names, alarm),
                    "screen": screen,
                    "component_type": component["type"],
                    "component_id": component["id"],
                    "comment": component["comment"],
                    "node_type": node_name,
                    "context": "/".join(chain_names),
                    "source_file": path.relative_to(project_dir).as_posix(),
                    "register_id": child_text(element, "RegisterId"),
                    "device_id": connection["device_id"],
                    "alarm_zh": alarm["zh"] if alarm else "",
                    "alarm_en": alarm["en"] if alarm else "",
                    "alarm_es": alarm["es"] if alarm else "",
                    "alarm_duration": alarm["duration"] if alarm else "",
                    "alarm_buzzer": alarm["buzzer"] if alarm else "",
                    "alarm_id": alarm["id"] if alarm else "",
                }
            )

    return occurrences, parsed_files, failed_files


def aggregate_points(occurrences, connection):
    grouped = collections.defaultdict(list)
    for item in occurrences:
        if not item.get("active", True):
            continue
        grouped[(item["station"], item["address"])].append(item)

    points = []
    sorted_keys = sorted(grouped, key=lambda item: (item[0], address_key(item[1])))
    for serial, group_key in enumerate(sorted_keys, 1):
        station, address = group_key
        rows = grouped[group_key]
        first = rows[0]

        def joined(field):
            return "; ".join(sorted(set(row[field] for row in rows if row[field])))

        def effective_limit(field, choose):
            values = []
            for row in rows:
                try:
                    if row.get(field, "") != "":
                        values.append(float(row[field]))
                except ValueError:
                    pass
            if not values:
                return ""
            value = choose(values)
            return str(int(value)) if value.is_integer() else str(value)

        usages = set(row["usage"] for row in rows)
        if "写入" in usages and ("读取" in usages or "报警读取" in usages):
            usage = "读写"
        elif "写入" in usages:
            usage = "写入"
        elif "报警读取" in usages and "读取" not in usages:
            usage = "报警读取"
        else:
            usage = "读取"

        points.append(
            {
                "serial": serial,
                "station": station,
                "address_space": first["address_space"],
                "address": address,
                "main_address": first["main_address"],
                "pdu_offset_candidate": first["pdu_offset_candidate"],
                "base_address_no": connection["base_address_no"],
                "address_width": joined("address_width"),
                "data_types": joined("data_type"),
                "min_value": effective_limit("min_value", max),
                "max_value": effective_limit("max_value", min),
                "decimal_places": str(max(int(row.get("decimal_places") or 0) for row in rows)),
                "usage": usage,
                "screens": joined("screen"),
                "component_types": joined("component_type"),
                "comments": joined("comment"),
                "alarm_zh": joined("alarm_zh"),
                "alarm_en": joined("alarm_en"),
                "alarm_es": joined("alarm_es"),
                "occurrence_count": len(rows),
                "source_files": joined("source_file"),
                "node_types": joined("node_type"),
            }
        )
    return points


def compact_ranges(points, prefix):
    numbers = sorted(
        set(point["main_address"] for point in points if point["address_space"] == prefix)
    )
    if not numbers:
        return []
    ranges = []
    start = previous = numbers[0]
    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
            continue
        ranges.append(
            prefix + str(start)
            if start == previous
            else prefix + str(start) + "-" + prefix + str(previous)
        )
        start = previous = number
    ranges.append(
        prefix + str(start)
        if start == previous
        else prefix + str(start) + "-" + prefix + str(previous)
    )
    return ranges


def write_csv(path, points):
    ensure_parent(path)
    headers = [
        ("序号", "serial"),
        ("站号", "station"),
        ("地址区", "address_space"),
        ("逻辑地址", "address"),
        ("主地址", "main_address"),
        ("候选PDU偏移", "pdu_offset_candidate"),
        ("地址基准", "base_address_no"),
        ("数据宽度", "address_width"),
        ("数据类型", "data_types"),
        ("最小值", "min_value"),
        ("最大值", "max_value"),
        ("小数位", "decimal_places"),
        ("用途", "usage"),
        ("关联页面", "screens"),
        ("控件类型", "component_types"),
        ("备注", "comments"),
        ("中文说明", "alarm_zh"),
        ("英文说明", "alarm_en"),
        ("西班牙语说明", "alarm_es"),
        ("出现次数", "occurrence_count"),
        ("源文件", "source_files"),
        ("来源节点", "node_types"),
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow([title for title, _ in headers])
        for point in points:
            writer.writerow([point[key] for _, key in headers])


def build_payload(project_dir, connection, occurrences, points, parsed_files, failed_files):
    counts_by_prefix = collections.Counter(point["address_space"] for point in points)
    counts_by_usage = collections.Counter(point["usage"] for point in points)
    alarms = [item for item in occurrences if item["usage"] == "报警读取"]
    return {
        "metadata": {
            "project": project_dir.name,
            "project_path": str(project_dir.resolve()),
            "connection": connection,
            "parsed_files": parsed_files,
            "failed_files": failed_files,
            "binding_occurrences": len(occurrences),
            "effective_binding_occurrences": sum(
                item.get("active", True) for item in occurrences
            ),
            "unique_points": len(points),
            "counts_by_prefix": dict(counts_by_prefix),
            "counts_by_usage": dict(counts_by_usage),
            "ranges": {
                prefix: compact_ranges(points, prefix)
                for prefix in ("0X", "1X", "3X", "4X")
            },
            "notes": [
                "This is the set of Modbus points referenced by the HMI, not the complete MCU protocol map.",
                "PDU offsets are candidates derived from BaseAddressNo and require MCU or wire-level verification.",
                "Local HMI addresses such as RW/LW/SRW/SRB/LB are excluded.",
                "Populated control-notification templates are retained but marked inactive unless their IsNotice flag is true.",
            ],
        },
        "points": points,
        "occurrences": occurrences,
        "alarms": alarms,
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="FStudio project directory")
    parser.add_argument("--output-csv", required=True, help="Unique point CSV output")
    parser.add_argument("--output-json", required=True, help="Detailed JSON output")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv or sys.argv[1:])
    project_dir = Path(args.project).resolve()
    connect_path = project_dir / "HMI" / "System" / "ConnectInfo.cfg"
    if not connect_path.is_file():
        raise SystemExit("ConnectInfo.cfg not found: " + str(connect_path))

    connection = find_com1_modbus(connect_path)
    occurrences, parsed_files, failed_files = scan_project(project_dir, connection)
    points = aggregate_points(occurrences, connection)
    payload = build_payload(
        project_dir, connection, occurrences, points, parsed_files, failed_files
    )

    write_csv(args.output_csv, points)
    ensure_parent(args.output_json)
    with open(args.output_json, "w", encoding="utf-8") as output:
        json.dump(payload, output, ensure_ascii=False, indent=2, sort_keys=True)
        output.write("\n")

    print("Parsed XML files: {0}".format(parsed_files))
    print("Parse failures: {0}".format(len(failed_files)))
    print("Binding occurrences: {0} ({1} effective)".format(
        len(occurrences), sum(item.get("active", True) for item in occurrences)))
    print("Unique Modbus points: {0}".format(len(points)))
    print("CSV: {0}".format(args.output_csv))
    print("JSON: {0}".format(args.output_json))


if __name__ == "__main__":
    main()

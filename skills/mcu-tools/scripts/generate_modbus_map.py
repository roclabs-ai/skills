#!/usr/bin/env python3
"""Initialize config/modbus-map.csv or generate modbus_points sources.

The project-controlled map is the source of truth for generated C. Use
--refresh-map explicitly to replace it from the FStudio extraction CSV.

Python 3.5+ compatible (no f-strings).
"""

from __future__ import print_function

import argparse
import csv
import os
import re
import sys
import product_profile


ADDRESS_RE = re.compile(r"^(0X|4X)(\d+)$")

APPROVAL_FIELDS = [
    "point_id", "control_set_sha256", "protocol_evidence", "bench_evidence",
    "reviewer", "review_date", "approved",
]

MAP_FIELDS = [
    "point_id",
    "station",
    "area",
    "logical_addr",
    "main_addr",
    "pdu_offset",
    "base_addr",
    "data_type",
    "byte_order",
    "read_fc",
    "write_fc",
    "access",
    "scale",
    "value_offset",
    "unit",
    "min_value",
    "max_value",
    "default_value",
    "poll_group",
    "machine",
    "firmware",
    "safety_level",
    "write_enabled",
    "pages",
    "widget_types",
    "source_files",
    "source_nodes",
    "label_zh",
    "label_en",
    "label_es",
    "notes",
    "confirmed",
]


def ensure_parent(path):
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)


def c_ident(area, main_addr):
    if area == "0X":
        return "MB_COIL_%d" % main_addr
    if area == "4X":
        return "MB_HR_%d" % main_addr
    raise ValueError("unsupported area: %s" % area)


def c_string(value):
    if value is None:
        value = ""
    text = str(value)
    text = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return '"%s"' % text


def c_float(value):
    text = str(value)
    if "." not in text and "e" not in text.lower():
        text += ".0"
    return text + "f"


def poll_group_for(row):
    usage = row.get("用途") or ""
    area = row.get("地址区") or ""
    main = int(row.get("主地址") or "0")
    pages = row.get("关联页面") or ""

    if usage == "报警读取":
        return "alarm"
    if area == "0X" and 201 <= main <= 318:
        return "fast"
    if area == "4X" and main >= 330:
        return "slow"
    if area == "4X" and main == 211:
        return "normal"  # Capture polls the two-register wash total intermittently.
    if area == "4X" and main in (3, 18, 19, 21, 23, 24, 25, 26, 28, 29, 30):
        return "fast"
    if "主界面" in pages or "台数" in pages:
        return "fast"
    if usage in ("写入", "读写"):
        return "normal"
    return "normal"


def access_for(usage):
    if usage == "写入":
        return "write"
    if usage == "读写":
        return "readwrite"
    if usage in ("读取", "报警读取"):
        return "read"
    return "read"


def read_fc_for(area, access):
    if access == "write":
        return "0"
    if area == "0X":
        return "1"  # Read Coils
    if area == "4X":
        return "3"  # Read Holding Registers
    return "0"


def write_fc_for(area, access, data_type=""):
    if access not in ("write", "readwrite"):
        return "0"
    if area == "0X":
        return "5"  # Write Single Coil (provisional)
    if area == "4X":
        if data_type in ("u32", "s32"):
            return "16"  # Write Multiple Registers, low word first
        return "6"  # Write Single Register (provisional)
    return "0"


def safety_level_for(row):
    usage = row.get("用途") or ""
    pages = row.get("关联页面") or ""
    if usage == "报警读取":
        return "alarm"
    keywords = ("复位", "旁路", "恢复出厂", "高级", "急停", "取消")
    for key in keywords:
        if key in pages:
            return "high"
    if usage in ("写入", "读写"):
        return "medium"
    return "none"


def convert_row(row):
    area = row["地址区"]
    main = int(row["主地址"])
    base = int(row.get("地址基准") or "1")
    pdu = int(row.get("候选PDU偏移") or (main - base))
    usage = row.get("用途") or "读取"
    access = access_for(usage)
    source_types = set(value.strip() for value in (row.get("数据类型") or "").split(";")
                       if value.strip())
    if area == "0X":
        data_type = "bool"
    elif "UInt32" in source_types:
        data_type = "u32"
    elif "Int32" in source_types:
        data_type = "s32"
    elif "Int16" in source_types:
        data_type = "s16"
    else:
        data_type = "u16"
    point_id = c_ident(area, main)
    type_min = -32768 if data_type == "s16" else -2147483648 if data_type == "s32" else 0
    type_max = 1 if data_type == "bool" else 32767 if data_type == "s16" else 2147483647 if data_type in ("u32", "s32") else 65535
    try:
        source_min = int(float(row.get("最小值") or type_min))
    except ValueError:
        source_min = type_min
    try:
        source_max = int(float(row.get("最大值") or type_max))
    except ValueError:
        source_max = type_max
    min_value = max(type_min, source_min)
    max_value = min(type_max, source_max)
    try:
        decimal_places = max(0, min(6, int(row.get("小数位") or 0)))
    except ValueError:
        decimal_places = 0
    scale = "1" if decimal_places == 0 else ("%.6f" % (10.0 ** -decimal_places)).rstrip("0")
    if min_value > max_value:
        min_value, max_value = type_min, type_max

    notes = []
    notes.append("pdu_offset_unconfirmed")

    return {
        "point_id": point_id,
        "station": row.get("站号") or "1",
        "area": area,
        "logical_addr": row.get("逻辑地址") or ("%s%d" % (area, main)),
        "main_addr": str(main),
        "pdu_offset": str(pdu),
        "base_addr": str(base),
        "data_type": data_type,
        "byte_order": "low_word_first"
                      if data_type in ("u32", "s32") else "na",
        "read_fc": read_fc_for(area, access),
        "write_fc": write_fc_for(area, access, data_type),
        "access": access,
        "scale": scale,
        "value_offset": "0",
        "unit": "",
        "min_value": str(min_value),
        "max_value": str(max_value),
        "default_value": "0",
        "poll_group": poll_group_for(row),
        "machine": "2nd-gen",
        "firmware": "unknown",
        "safety_level": safety_level_for(row),
        "write_enabled": "0",  # default deny
        "pages": row.get("关联页面") or "",
        "widget_types": row.get("控件类型") or "",
        "source_files": row.get("源文件") or "",
        "source_nodes": row.get("来源节点") or "",
        "label_zh": row.get("中文说明") or "",
        "label_en": row.get("英文说明") or "",
        "label_es": row.get("西班牙语说明") or "",
        "notes": ";".join(notes),
        "confirmed": "0",
    }


def load_extract_csv(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    if not rows:
        raise SystemExit("empty extract csv: %s" % path)
    return rows


def write_map_csv(path, rows):
    ensure_parent(path)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MAP_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def poll_group_enum(name):
    mapping = {
        "fast": "MB_POLL_FAST",
        "normal": "MB_POLL_NORMAL",
        "slow": "MB_POLL_SLOW",
        "alarm": "MB_POLL_ALARM",
    }
    return mapping[name]


def safety_enum(name):
    mapping = {
        "none": "MB_SAFETY_NONE",
        "alarm": "MB_SAFETY_ALARM",
        "medium": "MB_SAFETY_MEDIUM",
        "high": "MB_SAFETY_HIGH",
    }
    return mapping.get(name, "MB_SAFETY_NONE")


def access_enum(name):
    if name == "write":
        return "MB_ACCESS_WRITE"
    if name == "readwrite":
        return "MB_ACCESS_READWRITE"
    return "MB_ACCESS_READ"


def area_enum(name):
    if name == "0X":
        return "MB_AREA_COIL"
    if name == "4X":
        return "MB_AREA_HOLDING"
    return "MB_AREA_UNKNOWN"


def data_type_enum(name):
    if name == "bool":
        return "MB_TYPE_BOOL"
    if name == "u16":
        return "MB_TYPE_U16"
    if name == "s16":
        return "MB_TYPE_S16"
    if name == "u32":
        return "MB_TYPE_U32"
    if name == "s32":
        return "MB_TYPE_S32"
    return "MB_TYPE_U16"


def load_write_approvals(path):
    if not os.path.isfile(path):
        raise SystemExit("write approval CSV does not exist: %s" % path)
    with open(path, "r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != APPROVAL_FIELDS:
            raise SystemExit("invalid write approval CSV header: %s" % path)
        rows = list(reader)
    approvals = {}
    errors = []
    for row in rows:
        point_id = row.get("point_id", "")
        digest = row.get("control_set_sha256", "")
        if not point_id or point_id in approvals:
            errors.append("duplicate/empty write approval point: %s" % point_id)
            continue
        if not re.match(r"^[0-9a-f]{64}$", digest):
            errors.append("invalid control-set SHA-256 for %s" % point_id)
        if row.get("approved") not in ("0", "1"):
            errors.append("invalid approval flag for %s" % point_id)
        if row.get("approved") == "1" and (
                not row.get("protocol_evidence") or not row.get("bench_evidence") or
                not row.get("reviewer") or
                not re.match(r"^\d{4}-\d{2}-\d{2}$", row.get("review_date", ""))):
            errors.append("approved point lacks evidence/reviewer/date: %s" % point_id)
        approvals[point_id] = row
    if errors:
        for item in errors:
            sys.stderr.write("ERROR: %s\n" % item)
        raise SystemExit(1)
    return approvals


def load_review_hashes(path):
    if not os.path.isfile(path):
        raise SystemExit("write review point CSV does not exist: %s" % path)
    with open(path, "r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    hashes = {}
    errors = []
    for row in rows:
        point_id = row.get("point_id", "")
        digest = row.get("control_set_sha256", "")
        if not point_id or point_id in hashes:
            errors.append("duplicate/empty write review point: %s" % point_id)
            continue
        if not re.match(r"^[0-9a-f]{64}$", digest):
            errors.append("invalid write review hash for %s" % point_id)
        hashes[point_id] = digest
    if errors:
        for item in errors:
            sys.stderr.write("ERROR: %s\n" % item)
        raise SystemExit(1)
    return hashes


def validate_rows(rows, approvals=None, review_hashes=None):
    approvals = approvals or {}
    review_hashes = review_hashes or {}
    seen = set()
    point_ids = set(row.get("point_id", "") for row in rows)
    point_access = dict((row.get("point_id", ""), row.get("access", "")) for row in rows)
    errors = []
    for row in rows:
        key = (row["station"], row["area"], row["main_addr"])
        if key in seen:
            errors.append("duplicate address: %s" % (key,))
        seen.add(key)
        if row["area"] not in ("0X", "4X"):
            errors.append("unknown area for %s" % row["point_id"])
        if row["access"] == "write" and row["write_fc"] == "0":
            errors.append("write point without write fc: %s" % row["point_id"])
        if int(row["min_value"]) > int(row["max_value"]):
            errors.append("invalid range for %s" % row["point_id"])
        if row["read_fc"] not in ("0", "1", "2", "3", "4"):
            errors.append("unknown read fc for %s" % row["point_id"])
        if row["write_fc"] not in ("0", "5", "6", "15", "16"):
            errors.append("unknown write fc for %s" % row["point_id"])
        if row["access"] == "read" and row["write_enabled"] == "1":
            errors.append("read-only point marked write_enabled: %s" % row["point_id"])
        if row["access"] in ("write", "readwrite") and row["point_id"] not in review_hashes:
            errors.append("write point missing from control review: %s" % row["point_id"])
        if row["write_enabled"] == "1" and row["confirmed"] != "1":
            errors.append("write-enabled point is not confirmed: %s" % row["point_id"])
        if row["write_enabled"] == "1":
            approval = approvals.get(row["point_id"])
            if approval is None or approval.get("approved") != "1":
                errors.append("write-enabled point lacks approved evidence: %s" %
                              row["point_id"])
            elif review_hashes.get(row["point_id"]) != approval.get("control_set_sha256"):
                errors.append("write approval hash is stale: %s" % row["point_id"])
    for point_id in approvals:
        if point_id not in point_ids:
            errors.append("write approval references unknown point: %s" % point_id)
        elif point_access.get(point_id) not in ("write", "readwrite"):
            errors.append("write approval references read-only point: %s" % point_id)
    if errors:
        for item in errors:
            sys.stderr.write("ERROR: %s\n" % item)
        raise SystemExit(1)


def write_points_header(path, rows):
    ensure_parent(path)
    lines = []
    lines.append("/* Auto-generated by .agents/skills/mcu-tools/scripts/generate_modbus_map.py — do not edit. */")
    lines.append("#ifndef WASH_MODBUS_POINTS_H")
    lines.append("#define WASH_MODBUS_POINTS_H")
    lines.append("")
    lines.append('#include "modbus_types.h"')
    lines.append("")
    lines.append("#ifdef __cplusplus")
    lines.append('extern "C" {')
    lines.append("#endif")
    lines.append("")
    lines.append("enum {")
    for index, row in enumerate(rows):
        lines.append("    %s = %d," % (row["point_id"], index))
    lines.append("    MB_POINT_COUNT = %d" % len(rows))
    lines.append("};")
    lines.append("")
    lines.append("extern const mb_point_desc_t mb_points[MB_POINT_COUNT];")
    lines.append("")
    lines.append("const mb_point_desc_t *mb_point_by_id(int point_id);")
    lines.append("int mb_point_find(uint8_t station, mb_area_t area, uint16_t main_addr);")
    lines.append("")
    lines.append("#ifdef __cplusplus")
    lines.append("}")
    lines.append("#endif")
    lines.append("")
    lines.append("#endif /* WASH_MODBUS_POINTS_H */")
    lines.append("")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def designated(fields):
    """Name every field so a struct reorder cannot silently assign the wrong value."""
    return "    {\n" + "".join("        .%s = %s,\n" % pair for pair in fields) + "    },"


def write_points_source(path, rows):
    ensure_parent(path)
    lines = []
    lines.append("/* Auto-generated by .agents/skills/mcu-tools/scripts/generate_modbus_map.py — do not edit. */")
    lines.append('#include "modbus_points.h"')
    lines.append("")
    lines.append("#include <stddef.h>")
    lines.append("")
    lines.append("const mb_point_desc_t mb_points[MB_POINT_COUNT] = {")
    for row in rows:
        lines.append(designated([
            ("id", row["point_id"]),
            ("name", c_string(row["point_id"])),
            ("logical_addr", c_string(row["logical_addr"])),
            ("station", "(uint8_t)%s" % row["station"]),
            ("area", area_enum(row["area"])),
            ("main_addr", "(uint16_t)%s" % row["main_addr"]),
            ("pdu_offset", "(uint16_t)%s" % row["pdu_offset"]),
            ("base_addr", "(uint8_t)%s" % row["base_addr"]),
            ("data_type", data_type_enum(row["data_type"])),
            ("read_fc", "(uint8_t)%s" % row["read_fc"]),
            ("write_fc", "(uint8_t)%s" % row["write_fc"]),
            ("access", access_enum(row["access"])),
            ("scale", c_float(row["scale"])),
            ("value_offset", c_float(row["value_offset"])),
            ("unit", c_string(row["unit"])),
            ("min_value", row["min_value"]),
            ("max_value", row["max_value"]),
            ("default_value", row["default_value"]),
            ("poll_group", poll_group_enum(row["poll_group"])),
            ("machine", c_string(row["machine"])),
            ("firmware", c_string(row["firmware"])),
            ("safety_level", safety_enum(row["safety_level"])),
            ("write_enabled", "1" if row["write_enabled"] == "1" else "0"),
            ("confirmed", "1" if row["confirmed"] == "1" else "0"),
            ("pages", c_string(row["pages"])),
            ("label_zh", c_string(row["label_zh"])),
            ("label_en", c_string(row["label_en"])),
        ]))
    lines.append("};")
    lines.append("")
    lines.append("const mb_point_desc_t *mb_point_by_id(int point_id)")
    lines.append("{")
    lines.append("    if(point_id < 0 || point_id >= MB_POINT_COUNT) {")
    lines.append("        return NULL;")
    lines.append("    }")
    lines.append("    return &mb_points[point_id];")
    lines.append("}")
    lines.append("")
    lines.append("int mb_point_find(uint8_t station, mb_area_t area, uint16_t main_addr)")
    lines.append("{")
    lines.append("    int i;")
    lines.append("    for(i = 0; i < MB_POINT_COUNT; ++i) {")
    lines.append("        if(mb_points[i].station == station &&")
    lines.append("           mb_points[i].area == area &&")
    lines.append("           mb_points[i].main_addr == main_addr) {")
    lines.append("            return i;")
    lines.append("        }")
    lines.append("    }")
    lines.append("    return -1;")
    lines.append("}")
    lines.append("")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile")
    parser.add_argument(
        "--extract-csv",
        default=None,
        help="FStudio extraction unique-point CSV",
    )
    parser.add_argument(
        "--map-csv",
        default=None,
        help="Project-controlled Modbus map CSV",
    )
    parser.add_argument(
        "--approvals-csv",
        default=None,
        help="Evidence-bound write approvals (never generated implicitly)",
    )
    parser.add_argument(
        "--write-review-points",
        default=None,
        help="Current point/control semantic hashes",
    )
    parser.add_argument(
        "--header",
        default=None,
        help="Generated C header path",
    )
    parser.add_argument(
        "--source",
        default=None,
        help="Generated C source path",
    )
    parser.add_argument(
        "--refresh-map",
        action="store_true",
        help="Replace map CSV from FStudio extraction before generating",
    )
    parser.add_argument(
        "--map-only",
        action="store_true",
        help="Only initialize or validate config/modbus-map.csv",
    )
    args = parser.parse_args()
    config = product_profile.load(path=args.profile)
    for field, key in (("extract_csv", "extract_csv"), ("map_csv", "map_csv"),
                       ("approvals_csv", "approvals_csv"), ("write_review_points", "write_review"),
                       ("header", "points_header"), ("source", "points_source")):
        if getattr(args, field) is None:
            setattr(args, field, os.path.join(product_profile.ROOT, config["paths"][key]))
    approvals = load_write_approvals(args.approvals_csv)
    review_hashes = load_review_hashes(args.write_review_points)

    if args.refresh_map:
        extract_rows = load_extract_csv(args.extract_csv)
        map_rows = [convert_row(row) for row in extract_rows]
        # Stable order: area then main address
        map_rows.sort(key=lambda r: (0 if r["area"] == "0X" else 1,
                                     int(r["main_addr"])))
        validate_rows(map_rows, approvals, review_hashes)
        write_map_csv(args.map_csv, map_rows)
        print("wrote %d points to %s" % (len(map_rows), args.map_csv))
    elif not os.path.isfile(args.map_csv):
        raise SystemExit(
            "map CSV does not exist: %s; initialize it with --refresh-map" %
            args.map_csv
        )

    # Always validate the frozen map; never replace approvals implicitly.
    with open(args.map_csv, "r", encoding="utf-8") as handle:
        frozen = list(csv.DictReader(handle))
    validate_rows(frozen, approvals, review_hashes)
    if args.map_only:
        print("validated %d points in %s" % (len(frozen), args.map_csv))
        return 0

    write_points_header(args.header, frozen)
    write_points_source(args.source, frozen)
    print("wrote %s and %s" % (args.header, args.source))
    return 0


if __name__ == "__main__":
    sys.exit(main())

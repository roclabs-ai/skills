#!/usr/bin/env python3
"""Embed original FStudio vehicle PNGs as LVGL image descriptors."""

from __future__ import print_function

import argparse
import base64
import os
import struct
import xml.etree.ElementTree as ET


ASSETS = (
    ("UI_ASSET_VEHICLE_SMALL", "vehicle_small", "一般车1.fsvg"),
    ("UI_ASSET_VEHICLE_TAXI", "vehicle_taxi", "计程车2.fsvg"),
    ("UI_ASSET_VEHICLE_SUV", "vehicle_suv", "越野车.fsvg"),
    ("UI_ASSET_VEHICLE_VAN", "vehicle_van", "厢型车.fsvg"),
    ("UI_ASSET_VEHICLE_REAR_NO_WASH", "vehicle_rear_no_wash", "后端不洗.fsvg"),
    ("UI_ASSET_VEHICLE_FRONT_NO_WASH", "vehicle_front_no_wash", "前端不洗.fsvg"),
)


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def image_data(path):
    root = ET.parse(path).getroot()
    for item in root.iter():
        if local_name(item.tag) == "ImageData" and item.text:
            data = base64.b64decode(item.text)
            if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 24:
                raise ValueError("Invalid embedded PNG in {0}".format(path))
            width, height = struct.unpack(">II", data[16:24])
            return data, width, height
    raise ValueError("No embedded ImageData in {0}".format(path))


def byte_lines(data):
    values = ["0x{0:02x}".format(value) for value in bytearray(data)]
    return ["    " + ", ".join(values[index:index + 12]) + ","
            for index in range(0, len(values), 12)]


def write_header(path):
    content = """#ifndef WASH_VEHICLE_ASSETS_H
#define WASH_VEHICLE_ASSETS_H

#include \"lvgl.h\"

typedef enum {
    UI_ASSET_NONE,
    UI_ASSET_VEHICLE_SMALL,
    UI_ASSET_VEHICLE_TAXI,
    UI_ASSET_VEHICLE_SUV,
    UI_ASSET_VEHICLE_VAN,
    UI_ASSET_VEHICLE_REAR_NO_WASH,
    UI_ASSET_VEHICLE_FRONT_NO_WASH,
} ui_asset_id_t;

const lv_image_dsc_t *vehicle_asset_image(ui_asset_id_t asset);

#endif
"""
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(content)


def write_source(path, graphics_dir):
    lines = ['#include "vehicle_assets.h"', ""]
    symbols = []
    for asset_id, symbol, filename in ASSETS:
        data, width, height = image_data(os.path.join(graphics_dir, filename))
        symbols.append((asset_id, symbol))
        lines.append("static const uint8_t {0}_data[] = {{".format(symbol))
        lines.extend(byte_lines(data))
        lines.extend([
            "};",
            "static const lv_image_dsc_t {0}_image = {{".format(symbol),
            "    .header.magic = LV_IMAGE_HEADER_MAGIC,",
            "    .header.cf = LV_COLOR_FORMAT_RAW_ALPHA,",
            "    .header.flags = 0,",
            "    .header.w = {0},".format(width),
            "    .header.h = {0},".format(height),
            "    .header.stride = 0,",
            "    .data_size = sizeof({0}_data),".format(symbol),
            "    .data = {0}_data,".format(symbol),
            "};",
            "",
        ])
    lines.extend([
        "const lv_image_dsc_t *vehicle_asset_image(ui_asset_id_t asset)",
        "{",
        "    switch(asset) {",
    ])
    for asset_id, symbol in symbols:
        lines.append("        case {0}: return &{1}_image;".format(asset_id, symbol))
    lines.extend([
        "        default: return NULL;",
        "    }",
        "}",
        "",
    ])
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project_dir")
    parser.add_argument("--header", default="src/ui/vehicle_assets.h")
    parser.add_argument("--source", default="src/ui/vehicle_assets.c")
    args = parser.parse_args()
    graphics_dir = os.path.join(os.path.abspath(args.project_dir), "HMI", "Lib", "Graphics")
    write_header(args.header)
    write_source(args.source, graphics_dir)
    print("Generated original vehicle assets from {0}".format(graphics_dir))


if __name__ == "__main__":
    main()

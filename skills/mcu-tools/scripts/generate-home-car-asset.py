#!/usr/bin/env python3
"""Embed the transparent home-page vehicle PNG as an LVGL image descriptor."""

from __future__ import print_function

import argparse
import struct


def byte_lines(data):
    values = ["0x{0:02x}".format(value) for value in bytearray(data)]
    return ["    " + ", ".join(values[index:index + 12]) + ","
            for index in range(0, len(values), 12)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image")
    parser.add_argument("--header", default="src/ui/home_car_asset.h")
    parser.add_argument("--source", default="src/ui/home_car_asset.c")
    args = parser.parse_args()
    with open(args.image, "rb") as stream:
        data = stream.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 24:
        raise SystemExit("expected a PNG image")
    width, height = struct.unpack(">II", data[16:24])
    header = """#ifndef WASH_HOME_CAR_ASSET_H
#define WASH_HOME_CAR_ASSET_H

#include "lvgl.h"

const lv_image_dsc_t *home_car_asset_image(void);

#endif
"""
    lines = ['#include "home_car_asset.h"', "", "static const uint8_t home_car_data[] = {"]
    lines.extend(byte_lines(data))
    lines.extend([
        "};",
        "",
        "static const lv_image_dsc_t home_car_image = {",
        "    .header.magic = LV_IMAGE_HEADER_MAGIC,",
        "    .header.cf = LV_COLOR_FORMAT_RAW_ALPHA,",
        "    .header.flags = 0,",
        "    .header.w = %d," % width,
        "    .header.h = %d," % height,
        "    .header.stride = 0,",
        "    .data_size = sizeof(home_car_data),",
        "    .data = home_car_data,",
        "};",
        "",
        "const lv_image_dsc_t *home_car_asset_image(void)",
        "{",
        "    return &home_car_image;",
        "}",
        "",
    ])
    with open(args.header, "w") as stream:
        stream.write(header)
    with open(args.source, "w") as stream:
        stream.write("\n".join(lines))
    print("Generated %dx%d home car asset" % (width, height))


if __name__ == "__main__":
    main()

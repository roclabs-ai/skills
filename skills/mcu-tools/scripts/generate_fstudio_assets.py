#!/usr/bin/env python3
"""Extract deduplicated PNG assets embedded in FStudio screen XML."""

from __future__ import print_function

import argparse
import base64
import hashlib
import os
import struct
import xml.etree.ElementTree as ET


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def xsi_type(element):
    for key, value in element.attrib.items():
        if local_name(key) == "type":
            return value
    return local_name(element.tag)


def image_data(element):
    for item in element.iter():
        if local_name(item.tag) != "ImageData":
            continue
        encoded = (item.text or "").strip()
        if not encoded:
            continue
        data = base64.b64decode(encoded)
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return data
    return None


def collect_assets(project_dir):
    frame_dir = os.path.join(project_dir, "HMI", "Frame")
    assets = {}
    instances = 0
    for directory, _, filenames in os.walk(frame_dir):
        for filename in sorted(filenames):
            if not filename.endswith(".wcfg"):
                continue
            path = os.path.join(directory, filename)
            try:
                root = ET.parse(path).getroot()
            except ET.ParseError:
                continue
            for element in root.iter():
                if local_name(element.tag) != "GraphicsBase" or xsi_type(element) != "StaticPictureInfo":
                    continue
                data = image_data(element)
                if data is None:
                    continue
                digest = hashlib.sha256(data).hexdigest()
                assets[digest] = data
                instances += 1

    thumbnail_dir = os.path.join(project_dir, "HMI", "Lib", "Graphics", "Thumbnails")
    if os.path.isdir(thumbnail_dir):
        for directory, _, filenames in os.walk(thumbnail_dir):
            for filename in sorted(filenames):
                if not filename.lower().endswith(".png"):
                    continue
                path = os.path.join(directory, filename)
                with open(path, "rb") as stream:
                    data = stream.read()
                if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                    continue
                digest = hashlib.sha256(data).hexdigest()
                assets[digest] = data
                instances += 1
    return assets, instances


def symbol(digest):
    return "UI_FSTUDIO_ASSET_%s" % digest[:16].upper()


def c_name(digest):
    return "fstudio_asset_%s" % digest[:16].lower()


def png_size(data):
    if len(data) < 24 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("invalid PNG data")
    return struct.unpack(">II", data[16:24])


def write_header(path, digests):
    lines = [
        "#ifndef WASH_FSTUDIO_ASSETS_H",
        "#define WASH_FSTUDIO_ASSETS_H",
        "",
        "#include <stdint.h>",
        "#include \"lvgl.h\"",
        "",
        "typedef enum {",
        "    UI_FSTUDIO_ASSET_NONE = 0,",
    ]
    for index, digest in enumerate(digests, 1):
        lines.append("    %s = %d," % (symbol(digest), index))
    lines.append("    UI_FSTUDIO_ASSET_COUNT = %d," % (len(digests) + 1))
    lines.extend([
        "} ui_fstudio_asset_id_t;",
        "",
        "const lv_image_dsc_t *ui_fstudio_asset_image(ui_fstudio_asset_id_t asset);",
        "",
        "#endif",
        "",
    ])
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))


def append_byte_array(lines, name, data):
    lines.append("static const uint8_t %s_data[] = {" % name)
    for offset in range(0, len(data), 12):
        chunk = data[offset:offset + 12]
        lines.append("    %s," % ", ".join("0x%02x" % byte for byte in bytearray(chunk)))
    lines.append("};")


def write_source(path, assets, digests):
    lines = [
        "#include \"fstudio_assets.h\"",
        "",
        "/* Generated from embedded FStudio PNG data; identical images are deduplicated. */",
        "",
    ]
    for digest in digests:
        name = c_name(digest)
        data = assets[digest]
        width, height = png_size(data)
        append_byte_array(lines, name, data)
        lines.extend([
            "static const lv_image_dsc_t %s_image = {" % name,
            "    .header.magic = LV_IMAGE_HEADER_MAGIC,",
            "    .header.cf = LV_COLOR_FORMAT_RAW_ALPHA,",
            "    .header.flags = 0,",
            "    .header.w = %d," % width,
            "    .header.h = %d," % height,
            "    .header.stride = 0,",
            "    .data_size = sizeof(%s_data)," % name,
            "    .data = %s_data," % name,
            "};",
            "",
        ])
    lines.extend([
        "const lv_image_dsc_t *ui_fstudio_asset_image(ui_fstudio_asset_id_t asset)",
        "{",
        "    switch(asset) {",
    ])
    for digest in digests:
        lines.append("        case %s: return &%s_image;" % (symbol(digest), c_name(digest)))
    lines.extend([
        "        default: return NULL;",
        "    }",
        "}",
        "",
    ])
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_dir")
    parser.add_argument("--header", default="src/ui/fstudio_assets.h")
    parser.add_argument("--source", default="src/ui/fstudio_assets.c")
    args = parser.parse_args()

    assets, instances = collect_assets(args.project_dir)
    digests = sorted(assets)
    for path in (args.header, args.source):
        parent = os.path.dirname(os.path.abspath(path))
        if not os.path.isdir(parent):
            os.makedirs(parent)
    write_header(args.header, digests)
    write_source(args.source, assets, digests)
    print("Generated %d deduplicated FStudio PNG assets from %d instances" %
          (len(digests), instances))


if __name__ == "__main__":
    main()

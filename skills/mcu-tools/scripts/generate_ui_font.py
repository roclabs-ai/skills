#!/usr/bin/env python3
"""Generate the compact shared or 20px home LVGL font used by the HMI."""

from __future__ import print_function

import argparse
import glob
import json
import os
import re
import subprocess
import unicodedata


from product_profile import ROOT
from generate_lvgl_screens import first_label
DEFAULT_FONT = os.path.join(
    ROOT, "third_party", "lvgl", "scripts", "built_in_font", "SourceHanSansSC-Normal.otf"
)
EXPLICIT_LATIN = "áéíóúüñÁÉÍÓÚÜÑ¿¡"
# Retain existing shared glyphs from legacy secondary labels even though the
# active generator selects only the first supported label for those widgets.
SHARED_BASE_SYMBOLS = "体准化印合媒宏库引打整片询远"
FONT_CONVERTER = "lv_font_conv@1.5.3"
# Preserve every glyph in the original hand-generated home font. Only the
# controls using ui_font_home_20 add their state text, not the entire project.
HOME_BASE_SYMBOLS = "车型选择养护设定台数显示取消选项程式一二三四走行脉冲排水参数设置前进启动暂停复位长按锁屏顶刷升降侧刷开小刷后视镜躲避顶风轮当前报警无中"
# Keep aligned with home_direct_button() in src/ui/ui.c.
HOME_COMPONENT_IDS = set(("8", "9", "10", "11", "12", "13", "14", "15", "16", "17",
                          "18", "19", "20", "21", "22", "23", "24", "25", "26", "27",
                          "31", "32", "33", "34"))


def add_text(characters, text):
    for character in text or "":
        if ord(character) > 126 and unicodedata.category(character)[0] not in ("C", "Z"):
            characters.add(character)


def collect_symbols(model_path):
    characters = set(EXPLICIT_LATIN + SHARED_BASE_SYMBOLS)
    source_paths = (
        os.path.join(ROOT, "src", "ui", "ui.c"),
        os.path.join(ROOT, "src", "ui", "ui_common.c"),
        os.path.join(ROOT, "src", "ui", "ui_login_view.c"),
        os.path.join(ROOT, "src", "ui", "ui_input_view.c"),
        os.path.join(ROOT, "src", "ui", "ui_wifi.c"),
        os.path.join(ROOT, "src", "ui", "ui_users.c"),
        os.path.join(ROOT, "src", "ui", "ui_feedback.c"),
        os.path.join(os.path.dirname(os.path.realpath(__file__)), "generate_lvgl_screens.py"),
        os.path.join(ROOT, "src", "ui", "generated_screens.c"),
    )
    for path in source_paths:
        with open(path, "r", encoding="utf-8") as stream:
            add_text(characters, stream.read())
    with open(model_path, "r", encoding="utf-8") as stream:
        model = json.load(stream)
    for screen in model["screens"]:
        add_text(characters, screen["name"])
        for widget in screen["widgets"]:
            # Use the same supported, selected labels as the page generator.
            # Some unused legacy secondary strings contain unsupported Arabic.
            for language in ("1", "2", "3"):
                add_text(characters, first_label(widget, language))
    return "".join(sorted(characters))


def collect_home_symbols(model_path):
    characters = set(HOME_BASE_SYMBOLS)
    with open(model_path, "r", encoding="utf-8") as stream:
        model = json.load(stream)
    for screen in model["screens"]:
        if screen["name"] != "主界面":
            continue
        for widget in screen["widgets"]:
            if widget["type"] != "SwitchInfo" or str(widget["component_id"]) not in HOME_COMPONENT_IDS:
                continue
            for text in widget.get("texts", {}).get("1", []):
                add_text(characters, text)
            for state in widget.get("tag_states", []):
                add_text(characters, state.get("languages", {}).get("1", {}).get("text", ""))
    return "".join(sorted(characters))


def check_glyph_coverage(path, symbols):
    with open(path, "r", encoding="utf-8") as stream:
        generated = stream.read()
    available = set(int(value, 16) for value in
                    re.findall(r"/\* U\+([0-9A-Fa-f]+) ", generated))
    required = set(range(0x20, 0x7F)) | set(ord(character) for character in symbols)
    missing = sorted(required - available)
    if missing:
        raise ValueError("Font is missing required glyphs: %s" %
                         ", ".join("U+%04X (%s)" % (value, chr(value)) for value in missing))
    print("Verified %d required glyphs in %s" % (len(required), path))


def converter_command(offline):
    # An installed npx package can exist without cached registry metadata.
    # Execute that pinned local copy directly before asking npm to resolve it.
    local_packages = [os.path.join(ROOT, "node_modules", "lv_font_conv")]
    local_packages.extend(sorted(glob.glob(os.path.expanduser(
        "~/.npm/_npx/*/node_modules/lv_font_conv"))))
    for package in local_packages:
        try:
            with open(os.path.join(package, "package.json"), "r", encoding="utf-8") as stream:
                version = json.load(stream).get("version")
        except (IOError, ValueError):
            continue
        script = os.path.join(package, "lv_font_conv.js")
        if version == FONT_CONVERTER.split("@")[1] and os.path.isfile(script):
            return ["node", script]
    return ["npx"] + (["--offline"] if offline else []) + ["--yes", FONT_CONVERTER]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=os.path.join(
        ROOT, "outputs", "fstudio-screen-model", "screens.json"))
    parser.add_argument("--font", default=DEFAULT_FONT)
    parser.add_argument("--preset", choices=("shared", "home"), default="shared")
    parser.add_argument("--output", default=None)
    parser.add_argument("--offline", action="store_true", help="Use only the local npm cache")
    parser.add_argument("--check", action="store_true", help="Check glyph coverage without regenerating")
    args = parser.parse_args()

    home = args.preset == "home"
    font_name = "ui_font_home_20" if home else "ui_font_cjk_16"
    output = args.output or os.path.join(ROOT, "src", "ui", font_name + ".c")
    symbols = collect_home_symbols(args.model) if home else collect_symbols(args.model)
    if args.check:
        check_glyph_coverage(output, symbols)
        return
    font_argument = os.path.relpath(os.path.abspath(args.font), ROOT)
    output_argument = os.path.relpath(os.path.abspath(output), ROOT)
    command = converter_command(args.offline) + [
        "--size", "20" if home else "16", "--bpp", "4",
        "--format", "lvgl", "--font", font_argument, "--range", "0x20-0x7E",
        "--symbols", symbols, "--no-compress", "--no-prefilter",
        "--force-fast-kern-format", "--lv-include", "lvgl.h",
        "--lv-font-name", font_name, "-o", output_argument,
    ]
    subprocess.check_call(command, cwd=ROOT)
    with open(output, "rb") as stream:
        generated = stream.read().rstrip() + b"\n"
    with open(output, "wb") as stream:
        stream.write(generated)
    check_glyph_coverage(output, symbols)
    print("Generated %s with %d non-ASCII symbols" % (output, len(symbols)))


if __name__ == "__main__":
    main()

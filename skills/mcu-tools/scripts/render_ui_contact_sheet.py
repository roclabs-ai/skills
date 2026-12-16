#!/usr/bin/env python3
"""Render every generated screen and assemble a lightweight visual-audit contact sheet."""

from __future__ import print_function

import argparse
import json
import html
import re
import os
import shutil
import subprocess
import tempfile


from product_profile import ROOT
SOURCE_WIDTH = 1024
SOURCE_HEIGHT = 600
THUMB_WIDTH = SOURCE_WIDTH
THUMB_HEIGHT = SOURCE_HEIGHT
COLUMNS = 4
GAP = 2
MARGIN = 2


def read_ppm(path):
    with open(path, "rb") as stream:
        magic = stream.readline().strip()
        dimensions = stream.readline().strip()
        maximum = stream.readline().strip()
        pixels = stream.read()
    if magic != b"P6" or dimensions != b"1024 600" or maximum != b"255":
        raise RuntimeError("invalid simulator screenshot: %s" % path)
    if len(pixels) != SOURCE_WIDTH * SOURCE_HEIGHT * 3:
        raise RuntimeError("invalid simulator screenshot size: %s" % path)
    return pixels


def copy_thumbnail(canvas, canvas_width, pixels, column, row):
    target_x = MARGIN + column * (THUMB_WIDTH + GAP)
    target_y = MARGIN + row * (THUMB_HEIGHT + GAP)
    for y in range(THUMB_HEIGHT):
        source_y = y * SOURCE_HEIGHT // THUMB_HEIGHT
        target_offset = ((target_y + y) * canvas_width + target_x) * 3
        for x in range(THUMB_WIDTH):
            source_x = x * SOURCE_WIDTH // THUMB_WIDTH
            source_offset = (source_y * SOURCE_WIDTH + source_x) * 3
            offset = target_offset + x * 3
            canvas[offset:offset + 3] = pixels[source_offset:source_offset + 3]


def write_review(args, screens, temporary, environment, ffmpeg):
    # Use the runtime's explicit classification instead of guessing from numbering.
    with open(os.path.join(ROOT, "src", "ui", "ui.c"), encoding="utf-8") as stream:
        source = stream.read()
    notice_names = set()
    for array in ("platform_disabled", "native_replaced"):
        match = re.search(r"const char \*const " + array + r"\[\] = \{(.*?)\};", source, re.S)
        if match is None:
            raise RuntimeError("missing runtime screen classification: " + array)
        notice_names.update(re.findall(r'"([^"\n]+)"', match.group(1)))
    groups = [("business", "业务页面", []), ("legacy", "公共层与旧系统页面", []),
              ("notices", "功能说明页面", [])]
    for number, screen in enumerate(screens):
        group = 1 if screen["category"] in ("Common", "Keyboard", "System") else (2 if screen["name"] in notice_names else 0)
        groups[group][2].append((number, screen["name"], "pages/%02d.png" % number))
    previews = [
        ("numeric", "数字输入（4X57，预览）", ["--access-level", "4", "--screen", "home", "--input-preview", "4X57"]),
        ("password", "受限页面触发密码输入", ["--access-level", "0", "--screen", "Parameter Settings"]),
        ("side-brush", "参数页上的侧刷设置弹窗", ["--access-level", "4", "--screen", "Parameter Settings", "--popup", "Side Brush Settings"]),
    ]
    states = []
    states_dir = os.path.join(args.output_dir, "states")
    os.makedirs(states_dir, exist_ok=True)
    for name, title, options in previews:
        ppm = os.path.join(temporary, name + ".ppm")
        subprocess.check_call([args.binary, "--no-touch", "--no-modbus", "--language", args.language] + options +
                              ["--screenshot", ppm, "--screenshot-delay-ms", "700"], cwd=ROOT, env=environment,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        read_ppm(ppm)
        subprocess.check_call([ffmpeg, "-loglevel", "error", "-i", ppm, "-frames:v", "1",
                               os.path.join(states_dir, name + ".png"), "-y"])
        states.append((name, title, "states/" + name + ".png"))
    for key, title, entries in groups:
        if not entries:
            continue
        folder = os.path.join(temporary, key)
        os.makedirs(folder)
        for index, (number, _, _) in enumerate(entries):
            shutil.copyfile(os.path.join(temporary, "%02d.ppm" % number), os.path.join(folder, "%02d.ppm" % index))
        rows = (len(entries) + COLUMNS - 1) // COLUMNS
        target = "contact-sheet.png" if key == "business" else key + "-contact-sheet.png"
        subprocess.check_call([ffmpeg, "-loglevel", "error", "-framerate", "1", "-i", os.path.join(folder, "%02d.ppm"),
                               "-vf", "tile=%dx%d:padding=2:margin=2" % (COLUMNS, rows),
                               "-frames:v", "1", os.path.join(args.output_dir, target), "-y"])
    groups.append(("states", "实际弹窗状态", states))
    with open(os.path.join(args.output_dir, "review.html"), "w", encoding="utf-8") as stream:
        stream.write('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>页面截图检查</title><style>body{font:16px system-ui;margin:32px;background:#eef2f6;color:#14283e}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:20px}figure{margin:0;background:white;padding:12px}img{width:100%;height:auto}figcaption{padding:8px}a{color:#164f86}</style><h1>页面截图检查</h1><p>点击图片查看原始尺寸。截图使用模拟器，未连接设备。</p>')
        stream.write('<p>弹窗覆盖：数字输入预览、权限触发密码输入、侧刷设置弹窗。尚未覆盖：操作确认、系统消息、通信异常及所有输入类型。静态截图不等于交互验收。</p>')
        for key, title, entries in groups:
            stream.write('<h2>%s · %d</h2><section>' % (title, len(entries)))
            for number, name, path in entries:
                label = html.escape(str(number) + " · " + name)
                stream.write('<figure><a href="%s"><img loading="lazy" src="%s" alt="%s"></a><figcaption>%s</figcaption></figure>' % (path, path, label, label))
            stream.write('</section>')
        stream.write('</html>')
    print("review groups: " + ", ".join("%s=%d" % (key, len(entries)) for key, _, entries in groups))


def render(args):
    with open(args.model, "r", encoding="utf-8") as stream:
        screens = json.load(stream)["screens"]
    if not os.path.isfile(args.binary):
        raise SystemExit("missing simulator binary: %s" % args.binary)
    if not os.path.isdir(args.output_dir):
        os.makedirs(args.output_dir)

    rows = (len(screens) + COLUMNS - 1) // COLUMNS
    canvas_width = MARGIN * 2 + COLUMNS * THUMB_WIDTH + (COLUMNS - 1) * GAP
    canvas_height = MARGIN * 2 + rows * THUMB_HEIGHT + (rows - 1) * GAP
    background = bytes((6, 22, 47))
    canvas = bytearray(background * (canvas_width * canvas_height))
    environment = os.environ.copy()
    environment["SDL_VIDEODRIVER"] = "dummy"
    environment["SDL_AUDIODRIVER"] = "dummy"
    temporary = tempfile.mkdtemp(prefix="wash-panel-visual-audit-")

    try:
        index_path = os.path.join(args.output_dir, "index.txt")
        with open(index_path, "w", encoding="utf-8") as index:
            for number, screen in enumerate(screens):
                screenshot = os.path.join(temporary, "%02d.ppm" % number)
                command = [
                    args.binary, "--no-touch", "--no-modbus", "--access-level", "4",
                    "--language", args.language, "--screen", screen["uuid"],
                    "--screenshot", screenshot, "--screenshot-delay-ms", str(args.delay_ms),
                ]
                subprocess.check_call(command, cwd=ROOT, env=environment,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                copy_thumbnail(canvas, canvas_width, read_ppm(screenshot),
                               number % COLUMNS, number // COLUMNS)
                index.write("%02d\t%s\t%s\n" %
                            (number, screen["name"], screen["uuid"]))

        ppm_path = os.path.join(args.output_dir, "all-contact-sheet.ppm")
        with open(ppm_path, "wb") as stream:
            stream.write(("P6\n%d %d\n255\n" %
                          (canvas_width, canvas_height)).encode("ascii"))
            stream.write(canvas)
        png_path = os.path.join(args.output_dir, "contact-sheet.png")
        ffmpeg = shutil.which("ffmpeg") if hasattr(shutil, "which") else None
        pages_dir = os.path.join(args.output_dir, "pages")
        if not os.path.isdir(pages_dir):
            os.makedirs(pages_dir)
        if ffmpeg is not None:
            page_pattern = os.path.join(temporary, "%02d.ppm")
            subprocess.check_call([ffmpeg, "-loglevel", "error", "-framerate", "1",
                                   "-start_number", "0", "-i", page_pattern,
                                   "-start_number", "0",
                                   os.path.join(pages_dir, "%02d.png"), "-y"])
            tile_filter = ("scale=%d:%d:flags=lanczos,"
                           "tile=%dx%d:padding=%d:margin=%d:color=0x06162F" %
                           (THUMB_WIDTH, THUMB_HEIGHT, COLUMNS, rows, GAP, MARGIN))
            subprocess.check_call([ffmpeg, "-loglevel", "error", "-framerate", "1",
                                   "-i", page_pattern, "-vf", tile_filter,
                                   "-frames:v", "1", png_path, "-y"])
            shutil.copyfile(png_path, os.path.join(args.output_dir, "all-contact-sheet.png"))
            write_review(args, screens, temporary, environment, ffmpeg)
            print("wrote %s" % png_path)
        else:
            for number in range(len(screens)):
                filename = "%02d.ppm" % number
                shutil.copyfile(os.path.join(temporary, filename),
                                os.path.join(pages_dir, filename))
            print("wrote %s (install ffmpeg for PNG output)" % ppm_path)
        print("saved %d full-size screenshots in %s" % (len(screens), pages_dir))
        print("indexed %d screens in %s" % (len(screens), index_path))
    finally:
        shutil.rmtree(temporary)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default=os.path.join(ROOT, "build", "wash-panel-simulator-mock"))
    parser.add_argument("--model", default=os.path.join(ROOT, "outputs", "fstudio-screen-model", "screens.json"))
    parser.add_argument("--output-dir", default=os.path.join(ROOT, "outputs", "ui-visual-audit"))
    parser.add_argument("--language", choices=("zh", "en", "es"), default="zh")
    parser.add_argument("--delay-ms", type=int, default=80)
    args = parser.parse_args()
    render(args)


if __name__ == "__main__":
    main()

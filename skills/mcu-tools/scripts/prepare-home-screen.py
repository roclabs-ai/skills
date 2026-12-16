#!/usr/bin/env python3
"""Convert a supplied UI reference image to a 1024x600 RGB565 LVGL asset."""

from __future__ import print_function

import argparse
import os
import struct

WIDTH = 1024
HEIGHT = 600


def convert(source, output, preview, dither=False):
    try:
        from PIL import Image
    except ImportError:
        raise SystemExit("Pillow is required; install it with: python3 -m pip install Pillow")

    with Image.open(source) as source_image:
        image = source_image.convert("RGB")
    resampling = getattr(Image, "Resampling", Image)
    image = image.resize((WIDTH, HEIGHT), resampling.LANCZOS)

    directory = os.path.dirname(output)
    if directory and not os.path.isdir(directory):
        os.makedirs(directory)

    pixels = bytearray(WIDTH * HEIGHT * 2)
    get_flattened_data = getattr(image, "get_flattened_data", None)
    image_pixels = get_flattened_data() if get_flattened_data is not None else image.getdata()
    bayer = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
    for index, (red, green, blue) in enumerate(image_pixels):
        if dither:
            threshold = bayer[(index // WIDTH) % 4][index % 4] * 16
            rgb565 = ((red * 31 + threshold) // 255 << 11) | \
                     ((green * 63 + threshold) // 255 << 5) | ((blue * 31 + threshold) // 255)
        else:
            rgb565 = ((red >> 3) << 11) | ((green >> 2) << 5) | (blue >> 3)
        struct.pack_into("<H", pixels, index * 2, rgb565)
    with open(output, "wb") as stream:
        stream.write(pixels)

    if preview:
        preview_dir = os.path.dirname(preview)
        if preview_dir and not os.path.isdir(preview_dir):
            os.makedirs(preview_dir)
        image.save(preview)

    print("Wrote {0} ({1} bytes)".format(output, os.path.getsize(output)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source")
    parser.add_argument("--output", default="assets/home-screen.rgb565")
    parser.add_argument("--preview", default="assets/home-screen-preview.png")
    parser.add_argument("--dither", action="store_true", help="Reduce gradient banding in RGB565 backgrounds")
    args = parser.parse_args()
    convert(args.source, args.output, args.preview, args.dither)


if __name__ == "__main__":
    main()

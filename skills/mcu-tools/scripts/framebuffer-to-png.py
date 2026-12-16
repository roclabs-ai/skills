#!/usr/bin/env python3
"""Convert the confirmed 1024x600 XRGB8888 framebuffer capture to PNG."""

from __future__ import print_function

import argparse
import os

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source")
    parser.add_argument("output")
    args = parser.parse_args()

    try:
        from PIL import Image
    except ImportError:
        raise SystemExit("Pillow is required; install it with: python3 -m pip install Pillow")

    with open(args.source, "rb") as stream:
        data = stream.read()

    expected = 1024 * 600 * 4
    if len(data) != expected:
        raise SystemExit("expected {0} bytes, got {1}".format(expected, len(data)))

    image = Image.frombytes("RGB", (1024, 600), data, "raw", "BGRX")
    output_dir = os.path.dirname(os.path.abspath(args.output))
    if not os.path.isdir(output_dir):
        os.makedirs(output_dir)
    image.save(args.output)
    print("Wrote {0}".format(args.output))


if __name__ == "__main__":
    main()

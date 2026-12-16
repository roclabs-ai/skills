#!/usr/bin/env python3
"""Cycle all generated screens repeatedly in one process and reject LVGL heap growth."""

from __future__ import print_function

import os
import re
import subprocess
import sys
from simulator_test_support import simulator_environment, run


from project_test_paths import ROOT
import product_profile
BINARY = os.path.join(ROOT, "build", "wash-panel-simulator-mock")
LINE_RE = re.compile(
    r"UI screen stress (\d+)/(\d+): screens=(\d+) used=(\d+) free=(\d+) "
    r"largest=(\d+) peak=(\d+) frag=(\d+)%"
)
BINDING_RE = re.compile(
    r"UI binding stress (\d+)/(\d+): objects=(\d+) text=(\d+) snapshot=(\d+) condition=(\d+)"
)


def main():
    process = run([BINARY, "--no-touch", "--access-level", "4", "--stress-screens", "3"],
                  cwd=ROOT, env=simulator_environment(), timeout=120)
    stdout, stderr = process.stdout, process.stderr
    if process.returncode != 0:
        raise AssertionError("screen stress failed (%d):\n%s\n%s" %
                             (process.returncode, stdout, stderr))
    records = [tuple(int(value) for value in match.groups())
               for match in LINE_RE.finditer(stderr)]
    if len(records) != 3:
        raise AssertionError("expected three screen-stress reports: " + stderr)
    expected = product_profile.load(ROOT)["inventory"]["baseline"]["screens"]
    if any(record[1] != 3 or record[2] != expected for record in records):
        raise AssertionError("stress did not cycle all %d generated screens" % expected)
    used = [record[3] for record in records]
    bindings = [tuple(int(value) for value in match.groups())
                for match in BINDING_RE.finditer(stderr)]
    if len(bindings) != 3 or any(record[2:] != bindings[0][2:] for record in bindings[1:]):
        raise AssertionError("live objects or bindings grew across screen cycles: %r" % (bindings,))
    if max(used[1:]) > used[0] + 64 * 1024:
        raise AssertionError("LVGL heap grew across repeated screen cycles: %r" % used)
    if any(record[5] < 1024 * 1024 or record[6] > 7 * 1024 * 1024 or
           record[7] > 20 for record in records):
        raise AssertionError("LVGL heap became excessively fragmented: %r" % (records,))
    print("ok: 3 x %d same-process screen cycles; used=%r" % (records[0][2], used))
    print("ok: stable live objects/text/snapshot/condition bindings: %r" % (bindings[0][2:],))
    return 0


if __name__ == "__main__":
    sys.exit(main())

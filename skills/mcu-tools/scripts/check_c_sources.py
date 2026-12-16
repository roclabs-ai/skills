#!/usr/bin/env python3
"""Run strict compiler warnings or static analysis on hand-written source files."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from mcu_project import project_root
ROOT = project_root()


def warning_command(entry):
    result = []
    args = iter(entry['arguments'])
    for arg in args:
        if arg in ('-o', '-MF', '-MT', '-MQ'):
            next(args)
        elif arg not in ('-c', '-MMD', '-MD', '-MP'):
            result.append(arg)
    return result + ['-fsyntax-only', '-Werror', '-Wshadow', '-Wformat=2']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('check', choices=['warnings', 'static'])
    parser.add_argument('--database', default='build/compile_commands.project.json')
    args = parser.parse_args()
    database = ROOT / args.database
    entries = json.loads(database.read_text())
    if not entries:
        parser.error('Compilation database is empty; run make compile-commands')
    if args.check == 'static':
        if not shutil.which('cppcheck'):
            parser.error('cppcheck is required for make check-static')
        return subprocess.call([
            'cppcheck', '--project=' + str(database),
            # Host targets use 8-bit chars. Cppcheck 2.7 does not derive CHAR_BIT
            # from the compiler's limits.h, causing a false Mbed TLS #error.
            '--platform=unix64', '-DCHAR_BIT=8',
            '--enable=warning,performance,portability', '--error-exitcode=1',
            '--inline-suppr', '--quiet',
            '--template={file}:{line}:{column}: {severity}: {message} [{id}]',
        ], cwd=str(ROOT))
    failures = 0
    for entry in entries:
        code = subprocess.call(warning_command(entry), cwd=entry['directory'])
        if code:
            failures += 1
    print('Strict warnings: {} source configurations, {} failed'.format(
        len(entries), failures))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())

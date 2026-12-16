#!/usr/bin/env python3
"""Export actual Makefile host compile commands without rebuilding the application."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

from mcu_project import project_root
ROOT = project_root()
TARGETS = ['simulator', 'simulator-mock', 'headless-host-rtu', 'washctl-host',
           'modbus-diag-host']
# These are generated translation units, not the hand-written code being checked.
GENERATED = {
    'src/ui/generated_screens.c', 'src/protocol/modbus_points.c',
    'src/business/wash_catalog_data.c', 'src/ui/fstudio_assets.c',
    'src/ui/vehicle_assets.c', 'src/ui/home_car_asset.c',
}


def handwritten(source):
    return ((source.startswith(('src/', 'cmd/')) or source == '.agents/skills/mcu-tools/scripts/modbus_diag.c')
            and source not in GENERATED
            and not source.startswith('src/ui/ui_font_'))


def parse_commands(output, root):
    entries = []
    seen = set()
    for line in output.splitlines():
        if not line or line[0] in '#\t':
            continue
        try:
            args = shlex.split(line)
        except ValueError:
            continue
        if '-c' not in args or '-o' not in args:
            continue
        source = args[args.index('-c') + 1]
        target = args[args.index('-o') + 1]
        if not source.endswith('.c') or not (root / source).is_file():
            continue
        if target in seen:
            continue
        seen.add(target)
        entries.append({'directory': str(root), 'file': source,
                        'arguments': args, 'output': target})
    if not entries:
        raise ValueError('Make produced no C compilation commands')
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='build/compile_commands.json')
    args = parser.parse_args()
    env = os.environ.copy()
    # Inherit explicit command-line assignments, but not a parent's jobserver or
    # dry-run flags. -B includes commands even when existing objects are current.
    env.pop('MAKEFLAGS', None)
    env.pop('MFLAGS', None)
    command = ['make', '--no-print-directory', '-Bn'] + TARGETS
    for name in ('HOST_CC', 'SANITIZE', 'SIMULATOR_CFLAGS', 'HOST_LDFLAGS'):
        if name in env:
            command.append(name + '=' + env[name])
    process = subprocess.run(command, cwd=str(ROOT), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if process.returncode:
        sys.stderr.write(process.stderr.decode('utf-8', errors='replace'))
        return process.returncode
    entries = parse_commands(process.stdout.decode('utf-8'), ROOT)
    destination = ROOT / args.output
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(entries, indent=2) + '\n')
    owned = [entry for entry in entries if handwritten(entry['file'])]
    destination.with_name('compile_commands.project.json').write_text(
        json.dumps(owned, indent=2) + '\n')
    print('Exported {} commands; {} hand-written source configurations: {}'.format(
        len(entries), len(owned), destination))
    return 0


if __name__ == '__main__':
    sys.exit(main())

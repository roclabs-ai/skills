#!/usr/bin/env python3
"""Prove local checks reject broken C and pinned WSS sources prepare from scratch."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

from project_test_paths import PATH_ROOT as ROOT
SCRIPTS = ROOT / '.agents/skills/mcu-tools/scripts'


def run(command, expected_code, message=None):
    result = subprocess.run(command, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=120)
    output = result.stdout.decode('utf-8', errors='replace')
    assert (result.returncode == 0) == (expected_code == 0), output
    if message:
        assert message in output, output


def check_c_gates(root):
    source = root / 'fixture.c'
    database = root / 'compile_commands.json'
    entry = {
        'directory': str(root), 'file': str(source),
        'arguments': shlex.split(os.environ.get('HOST_CC', 'cc')) +
                     ['-std=c11', '-Wall', '-Wextra', '-c', str(source),
                      '-o', str(root / 'fixture.o')],
    }
    database.write_text(json.dumps([entry]))
    command = [sys.executable, str(SCRIPTS / 'check_c_sources.py')]
    source.write_text('int main(void) { return 0; }\n')
    for mode in ('warnings', 'static'):
        run(command + [mode, '--database', str(database)], 0)
    source.write_text('int value; int main(void) { int value = 1; return value; }\n')
    run(command + ['warnings', '--database', str(database)], 1, 'shadow')
    source.write_text('#include <stdio.h>\nint main(void) { printf("%d", "bad"); return 0; }\n')
    run(command + ['warnings', '--database', str(database)], 1, 'format')
    source.write_text('int main(void) { int value; return value; }\n')
    run(command + ['static', '--database', str(database)], 1, 'uninitvar')
    print('ok: clean C passes; shadow, format and uninitialized-value errors fail')


def check_wss_sources(root):
    script = root / '.agents/skills/mcu-tools/scripts/prepare-wss-sources.sh'
    (root / 'config').mkdir(parents=True, exist_ok=True)
    (root / 'Makefile').touch()
    (root / 'config/product-profile.json').touch()
    script.parent.mkdir(parents=True)
    shutil.copyfile(str(SCRIPTS / 'project-root.sh'), str(script.parent / 'project-root.sh'))
    shutil.copyfile(str(SCRIPTS / script.name), str(script))
    for directory in ('download', 'patches'):
        shutil.copytree(str(ROOT / 'third_party' / directory),
                        str(root / 'third_party' / directory))
    # A clean extraction must work with GNU patch as well as the macOS tool.
    # The second call must preserve the already prepared source byte for byte.
    run(['sh', str(script)], 0)
    source = root / ('third_party/src/libwebsockets-4.3.3/lib/tls/mbedtls/'
                     'mbedtls-extensions.c')
    prepared = source.read_bytes()
    run(['sh', str(script)], 0)
    assert source.read_bytes() == prepared
    assert prepared.count(b'mbedtls 3.6 keeps this parser') == 1
    checksums = root / 'third_party/download/SHA256SUMS'
    rows = checksums.read_text().splitlines()
    rows = [' '.join(row.split()[:2] + ['0' * 64])
            if row.startswith('libwebsockets ') else row for row in rows]
    checksums.write_text('\n'.join(rows) + '\n')
    run(['sh', str(script)], 1, 'Checksum mismatch')
    print('ok: fresh WSS patch, repeated preparation and checksum rejection')


def main():
    with tempfile.TemporaryDirectory(prefix='wash-check-tools-') as temporary:
        root = Path(temporary)
        check_c_gates(root)
        check_wss_sources(root / 'wss')


if __name__ == '__main__':
    main()

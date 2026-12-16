#!/usr/bin/env python3
"""Prove sanitizer switching recompiles real host objects and unchanged builds do not."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from project_test_paths import PATH_ROOT as ROOT, SCRIPTS


def main():
    env = os.environ.copy()
    # The fixture owns its compiler flags; do not inherit a surrounding mode.
    for key in ('MAKEFLAGS', 'MFLAGS', 'MAKEOVERRIDES', 'SANITIZE',
                'SIMULATOR_CFLAGS', 'HOST_LDFLAGS'):
        env.pop(key, None)
    with tempfile.TemporaryDirectory(prefix='wash-build-modes-') as temporary:
        root = Path(temporary)
        shutil.copy2(str(ROOT / 'Makefile'), str(root / 'Makefile'))
        for name in ('src', 'config', str(SCRIPTS), '.agents/skills/mcu-tools/tests'):
            shutil.copytree(str(ROOT / name), str(root / name),
                            ignore=shutil.ignore_patterns('__pycache__'))
        objects = [root / 'build/test-alarm/src/alarm/wash_alarm.o',
                   root / 'build/test-credentials-device/src/security/wash_crypto.o']
        targets = ['build/alarm-test', 'build/credentials-device-test']

        def build(mode, extra=None):
            result = subprocess.run(['make', '-j2', 'SANITIZE=' + mode] +
                                    (extra if extra is not None else targets),
                                    cwd=str(root), env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=120)
            return result

        def successful(mode):
            result = build(mode)
            assert result.returncode == 0, result.stdout.decode('utf-8', errors='replace')

        previous = None
        for mode, symbol in (('', None), ('address', '__asan'), ('thread', '__tsan'), ('', None)):
            if previous is not None:
                time.sleep(1.05)  # GNU make 3.81 / filesystems with second resolution.
            successful(mode)
            now = [path.stat().st_mtime_ns for path in objects]
            if previous is not None:
                assert all(a > b for a, b in zip(now, previous)), 'mode switch kept old objects'
            for path in objects:
                symbols = subprocess.check_output(['nm', str(path)]).decode('utf-8')
                if symbol:
                    assert symbol in symbols, 'uninstrumented object: ' + str(path)
                else:
                    assert '__asan' not in symbols and '__tsan' not in symbols, str(path)
            successful(mode)
            assert now == [path.stat().st_mtime_ns for path in objects], 'no-op rebuild changed objects'
            previous = now
        subprocess.check_call([str(root / targets[0])], cwd=str(root), env=env)
        subprocess.check_call([str(root / targets[1])], cwd=str(root), env=env)
        for invalid in ('address,thread', 'address thread', 'address ', 'a%'):
            assert build(invalid).returncode != 0, 'invalid sanitizer mode accepted: ' + invalid
        assert build('address', ['all']).returncode != 0, 'device sanitizer build accepted'
    print('ok: normal/ASan+UBSan/TSan switches rebuild and instrument real objects; no-op builds stay unchanged')


if __name__ == '__main__':
    main()

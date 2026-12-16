#!/usr/bin/env python3
"""Exercise pinned image selection and wrapper arguments without a Docker daemon."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from project_test_paths import PATH_ROOT as ROOT
SCRIPTS = Path('.agents/skills/mcu-tools/scripts')


class TinaContainerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='wash tina ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / SCRIPTS).mkdir(parents=True)
        (self.root / 'Makefile').touch()
        (self.root / 'config').mkdir()
        (self.root / 'config/product-profile.json').touch()
        for name in ('project-root.sh', 'run-tina-container.sh', 'docker-build-device.sh'):
            shutil.copyfile(str(ROOT / SCRIPTS / name), str(self.root / SCRIPTS / name))
        shutil.copyfile(str(ROOT / 'config/tina-toolchain.lock'),
                        str(self.root / 'config/tina-toolchain.lock'))
        self.image = (self.root / 'config/tina-toolchain.lock').read_text().splitlines()[0].split()[1]
        self.log = self.root / 'docker.jsonl'
        executable = self.root / 'bin/docker'
        executable.parent.mkdir()
        executable.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
with open(os.environ['TINA_FIXTURE_LOG'], 'a') as stream:
    stream.write(json.dumps(args) + '\\n')
if args[:2] == ['image', 'inspect']:
    marker = pathlib.Path(os.environ['TINA_FIXTURE_LOG'] + '.pulled')
    if os.environ.get('TINA_FIXTURE_MISSING') == '1' and not marker.exists():
        sys.exit(1)
    print(os.environ.get('TINA_FIXTURE_PLATFORM', 'linux/arm64'))
elif args[0] == 'pull':
    if os.environ.get('TINA_FIXTURE_PULL_FAIL') == '1':
        sys.exit(1)
    pathlib.Path(os.environ['TINA_FIXTURE_LOG'] + '.pulled').touch()
elif args[0] == 'run':
    sys.exit(int(os.environ.get('TINA_FIXTURE_RUN_CODE', '0')))
else:
    sys.exit(2)
''')
        executable.chmod(0o755)
        self.env = os.environ.copy()
        for key in ('TINA_DOCKER_IMAGE', 'TINA_DOCKER_PLATFORM', 'DOCKER_BUILD_CLEAN',
                    'T113_BUILD_ID', 'CROSS_COMPILE', 'LIBMODBUS_DIR', 'LIBMODBUS_URL',
                    'LIBMODBUS_VERSION', 'BUILD_DIR', 'DEPS_DIR'):
            self.env.pop(key, None)
        self.env['PATH'] = str(executable.parent) + os.pathsep + self.env['PATH']
        self.env['TINA_FIXTURE_LOG'] = str(self.log)

    def invoke(self, script='run-tina-container.sh', args=None, success=True, message=None):
        result = subprocess.run(['sh', str(self.root / SCRIPTS / script)] +
                                (args if args is not None else ['true']),
                                cwd=str(self.root), env=self.env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=30)
        output = result.stdout.decode('utf-8', errors='replace')
        self.assertEqual(result.returncode == 0, success, output)
        if message:
            self.assertIn(message, output)
        return output

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_default_uses_locked_digest_and_explicit_platform(self):
        self.invoke(args=['printf', '%s', 'argument with spaces'])
        calls = self.calls()
        self.assertEqual(calls[0][-1], self.image)
        run = calls[-1]
        self.assertEqual(run[:6], ['run', '--rm', '--network', 'none', '--platform', 'linux/arm64'])
        self.assertIn('type=bind,src=' + str(self.root) + ',dst=/work', run)
        self.assertIn(self.image, run)
        self.assertEqual(run[-3:], ['printf', '%s', 'argument with spaces'])

    def test_print_needs_no_docker(self):
        output = self.invoke(args=['--print'])
        self.assertIn('image=' + self.image, output)
        self.assertEqual(self.calls(), [])

    def test_arm_mac_reports_why_an_amd64_pin_uses_emulation(self):
        uname = self.root / 'bin/uname'
        uname.write_text('#!/bin/sh\necho arm64\n')
        uname.chmod(0o755)
        self.env['TINA_DOCKER_PLATFORM'] = 'linux/amd64'
        self.env['TINA_DOCKER_IMAGE'] = 'sha256:' + 'a' * 64
        output = self.invoke(args=['--print'])
        self.assertIn('TINA_DOCKER_PLATFORM selected linux/amd64', output)
        self.assertIn('emulation', output)
        self.assertEqual(self.calls(), [])

    def test_mutable_short_or_multiline_references_fail_before_docker(self):
        for image in ('tina-qt:latest', 'sha256:1234', 'repo@sha256:' + 'g' * 64,
                      self.image + '\n' + self.image):
            with self.subTest(image=image):
                self.env['TINA_DOCKER_IMAGE'] = image
                self.invoke(success=False, message='tags are not accepted')
        self.assertEqual(self.calls(), [])

    def test_override_requires_platform_and_supports_immutable_arm64(self):
        self.env['TINA_DOCKER_IMAGE'] = 'example.invalid/tina@sha256:' + 'a' * 64
        self.invoke(success=False, message='explicitly')
        self.assertEqual(self.calls(), [])
        self.env['TINA_DOCKER_PLATFORM'] = 'linux/arm64'
        self.env['TINA_FIXTURE_PLATFORM'] = 'linux/arm64'
        self.invoke()
        self.assertIn('linux/arm64', self.calls()[-1])

    def test_wrong_architecture_is_rejected_before_starting_container(self):
        self.env['TINA_FIXTURE_PLATFORM'] = 'linux/amd64'
        self.invoke(success=False, message='architecture mismatch')
        self.assertFalse(any(call[0] == 'run' for call in self.calls()))

    def test_absent_registry_digest_is_pulled_by_that_exact_digest(self):
        self.env['TINA_FIXTURE_MISSING'] = '1'
        self.env['TINA_DOCKER_IMAGE'] = 'example.invalid/tina@sha256:' + 'a' * 64
        self.env['TINA_DOCKER_PLATFORM'] = 'linux/arm64'
        self.invoke()
        self.assertIn(['pull', '--platform', 'linux/arm64', self.env['TINA_DOCKER_IMAGE']], self.calls())
        self.assertEqual(self.calls()[-1][0], 'run')

    def test_failed_pull_does_not_start_build(self):
        self.env['TINA_FIXTURE_MISSING'] = '1'
        self.env['TINA_FIXTURE_PULL_FAIL'] = '1'
        self.env['TINA_DOCKER_IMAGE'] = 'example.invalid/tina@sha256:' + 'a' * 64
        self.env['TINA_DOCKER_PLATFORM'] = 'linux/arm64'
        self.invoke(success=False)
        self.assertFalse(any(call[0] == 'run' for call in self.calls()))

    def test_missing_local_image_id_does_not_pull_a_named_image(self):
        self.env['TINA_FIXTURE_MISSING'] = '1'
        self.invoke(success=False, message='not installed')
        self.assertEqual(len(self.calls()), 1)

    def test_device_wrapper_preserves_arguments_without_host_shell_expansion(self):
        payload = 'TARGET=$(touch injected); literal target'
        self.env['DOCKER_BUILD_CLEAN'] = '1'
        self.invoke('docker-build-device.sh', args=['all', payload])
        run = self.calls()[-1]
        self.assertIn(self.image, run)
        self.assertIn('WASH_BUILD_CLEAN=1', run)
        self.assertEqual(run[-2:], ['all', payload])
        self.assertFalse((self.root / 'injected').exists())

    def prepare_libmodbus(self, payload):
        for name in ('build-libmodbus.sh', 'prepare-libmodbus-sources.sh'):
            shutil.copyfile(str(ROOT / SCRIPTS / name), str(self.root / SCRIPTS / name))
        download = self.root / 'third_party/download'
        download.mkdir(parents=True)
        archive_path = download / 'libmodbus-3.1.12.tar.gz'
        with tarfile.open(str(archive_path), 'w:gz') as archive:
            member = tarfile.TarInfo('libmodbus-3.1.12/configure')
            member.size = len(payload)
            member.mode = 0o755
            archive.addfile(member, io.BytesIO(payload))
        digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
        (download / 'SHA256SUMS').write_text('libmodbus 3.1.12 ' + digest + '\n')
        return archive_path

    def test_libmodbus_wrapper_uses_shared_pin_and_maps_custom_paths(self):
        self.prepare_libmodbus(b'#!/bin/sh\nexit 0\n')
        self.env.update({'BUILD_DIR': str(self.root / 'custom build'),
                         'DEPS_DIR': str(self.root / 'custom deps'),
                         'TINA_FIXTURE_RUN_CODE': '99'})
        self.invoke('build-libmodbus.sh', args=[], success=False)
        run = self.calls()[-1]
        self.assertIn(self.image, run)
        self.assertEqual(run[-3:], ['/work/custom build/src/libmodbus-3.1.12',
                                    '/work/custom deps', '/work/custom build/build-arm'])

    def make(self, *args, **kwargs):
        result = subprocess.run(['make'] + list(args), env=self.env, cwd=str(self.root),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        output = result.stdout.decode('utf-8', errors='replace')
        self.assertEqual(result.returncode == 0, kwargs.get('success', True), output)
        return output

    def test_dpctl_builds_modbus_from_checked_source_without_host_docker(self):
        # Tiny configure fixture records the selected tool and installation path.
        # The real release archive is built separately with the Tina compiler.
        archive = self.prepare_libmodbus(br"""#!/bin/sh
set -eu
for arg in "$@"; do
    case "$arg" in
        --prefix=*) prefix=${arg#--prefix=} ;;
        CC=*) cc=${arg#CC=} ;;
    esac
done
[ "$cc" = "${CROSS_COMPILE}gcc" ]
mkdir -p "$prefix/lib" "$prefix/include/modbus"
printf '%s\n' "$cc" > "$prefix/lib/libmodbus.a"
touch "$prefix/include/modbus/modbus.h"
printf 'all:\n\t@:\ninstall:\n\t@:\n' > Makefile
""")
        shutil.copyfile(str(ROOT / 'Makefile'), str(self.root / 'Makefile'))
        (self.root / 'src').mkdir()
        gcc = self.root / 'bin/custom-gcc'
        gcc.write_text('#!/bin/sh\necho "${TEST_MACHINE:-arm-openwrt-linux-muslgnueabi}"\n')
        gcc.chmod(0o755)
        self.env['CROSS_COMPILE'] = str(self.root / 'bin/custom-')
        self.env['T113_BUILD_ID'] = 'a' * 64
        old = self.root / '.deps/t113/libmodbus/lib/libmodbus.a'
        old.parent.mkdir(parents=True)
        old.write_text('preserve old relink input')
        self.make('-B', 'check-libmodbus')
        deps = self.root / 'build/deps/t113'
        first = deps / ('a' * 64) / 'libmodbus/lib/libmodbus.a'
        self.assertEqual(first.read_text().strip(), str(gcc))
        self.assertNotIn('--in-container', self.make('check-libmodbus'))
        self.env['T113_BUILD_ID'] = 'b' * 64
        self.env['TEST_MACHINE'] = 'x86_64-linux-gnu'
        self.assertIn('Unexpected Tina target', self.make('libmodbus', success=False))
        self.env.pop('TEST_MACHINE')
        self.make('check-libmodbus')
        self.assertTrue((deps / ('b' * 64) / 'libmodbus/lib/libmodbus.a').exists())
        archive.write_bytes(b'corrupted source archive')
        self.assertIn('differs from the verified cache',
                      self.make('-B', 'check-libmodbus', success=False))
        self.assertEqual(first.read_text().strip(), str(gcc))
        self.assertEqual(old.read_text(), 'preserve old relink input')
        self.assertEqual(self.calls(), [])

    def test_dpctl_regenerates_page_bindings_outside_tracked_sources(self):
        self.env['T113_BUILD_ID'] = 'c' * 64
        for name in ('Makefile', 'apps/korea-home/generate_page_data.py',
                     'apps/korea-home/translations.py', 'assets/korea-o2-pages/pages.json',
                     'assets/korea-o2-pages/serial-button-audit.json'):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(ROOT / name), str(self.root / name))
        tracked = self.root / 'src/ui/korea_pages_data.c'
        tracked.parent.mkdir(parents=True)
        tracked.write_text('local changes')
        self.make('-B', 'build/device/korea_pages_data.c')
        self.assertEqual(tracked.read_text(), 'local changes')
        self.assertEqual((self.root / 'build/device/korea_pages_data.c').read_bytes(),
                         (ROOT / 'src/ui/korea_pages_data.c').read_bytes())


if __name__ == '__main__':
    unittest.main()

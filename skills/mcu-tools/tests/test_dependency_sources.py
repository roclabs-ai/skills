#!/usr/bin/env python3
"""Exercise dependency preparation with local Git history and archive fixtures."""
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from project_test_paths import PATH_ROOT as ROOT
SCRIPTS = Path('.agents/skills/mcu-tools/scripts')


class SourceFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='wash sources ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / SCRIPTS).mkdir(parents=True)
        (self.root / 'Makefile').touch()
        (self.root / 'config').mkdir()
        (self.root / 'config/product-profile.json').touch()
        for name in ('project-root.sh', 'fetch-lvgl.sh', 'prepare-libmodbus-sources.sh',
                     'build-libmodbus.sh', 'local-checks.sh'):
            shutil.copyfile(str(ROOT / SCRIPTS / name),
                            str(self.root / SCRIPTS / name))
        (self.root / 'third_party/download').mkdir(parents=True)
        self.env = os.environ.copy()
        for key in ('LVGL_VERSION', 'LVGL_DIR', 'LIBMODBUS_VERSION',
                    'LIBMODBUS_URL', 'BUILD_DIR', 'DEPS_DIR',
                    'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE'):
            self.env.pop(key, None)
        self.env['GIT_CONFIG_NOSYSTEM'] = '1'
        self.env['GIT_CONFIG_GLOBAL'] = os.devnull

    def run_command(self, command, succeeds=True, message=None, env=None):
        result = subprocess.run(command, cwd=str(self.root),
                                env=self.env if env is None else env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=60)
        output = result.stdout.decode('utf-8', errors='replace')
        self.assertEqual(result.returncode == 0, succeeds, output)
        if message:
            self.assertIn(message, output)
        return output.strip()

    def script(self, name, succeeds=True, message=None, arguments=None, env=None):
        return self.run_command(['sh', str(self.root / SCRIPTS / name)] +
                                (arguments or []), succeeds, message, env)


class LVGLSources(SourceFixture):
    def setUp(self):
        super().setUp()
        self.upstream = self.root / 'upstream'
        self.run_command(['git', 'init', '-q', str(self.upstream)])
        (self.upstream / 'lvgl.h').write_text('/* pinned source */\n')
        self.git('add', 'lvgl.h')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-q', '-m', 'Pinned source')
        self.pinned = self.git('rev-parse', 'HEAD')
        (self.upstream / 'lvgl.h').write_text('/* later source */\n')
        self.git('add', 'lvgl.h')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-q', '-m', 'Later source')
        self.later = self.git('rev-parse', 'HEAD')
        self.git('tag', 'v9.5.0')
        self.pin = self.root / 'third_party/lvgl.commit'
        self.pin.write_text(self.pinned + '\n')
        self.checkout = self.root / 'third_party/lvgl'
        # Redirect only this child process's official URL to a real local repo.
        self.env['GIT_CONFIG_COUNT'] = '1'
        self.env['GIT_CONFIG_KEY_0'] = 'url.{}.insteadOf'.format(self.upstream.as_uri())
        self.env['GIT_CONFIG_VALUE_0'] = 'https://github.com/lvgl/lvgl.git'

    def git(self, *arguments):
        return self.run_command(['git', '-C', str(self.upstream)] + list(arguments))

    def test_fetch_uses_commit_even_when_release_tag_points_elsewhere(self):
        self.script('fetch-lvgl.sh')
        actual = self.run_command(['git', '-C', str(self.checkout), 'rev-parse', 'HEAD'])
        self.assertEqual(actual, self.pinned)
        self.assertNotEqual(actual, self.later)
        self.assertEqual((self.checkout / 'lvgl.h').read_text(), '/* pinned source */\n')
        self.run_command(['git', '-C', str(self.checkout), 'symbolic-ref', '-q', 'HEAD'], False)
        before = (self.checkout / 'lvgl.h').stat().st_mtime_ns
        self.script('fetch-lvgl.sh', message='Using verified LVGL commit')
        self.assertEqual((self.checkout / 'lvgl.h').stat().st_mtime_ns, before)

    def test_wrong_existing_commit_is_rejected_and_preserved(self):
        self.pin.write_text(self.later + '\n')
        self.script('fetch-lvgl.sh')
        self.pin.write_text(self.pinned + '\n')
        self.script('fetch-lvgl.sh', False, 'LVGL commit mismatch')
        self.assertEqual(self.run_command(['git', '-C', str(self.checkout),
                                          'rev-parse', 'HEAD']), self.later)

    def test_local_changes_are_rejected_and_preserved(self):
        self.script('fetch-lvgl.sh')
        header = self.checkout / 'lvgl.h'
        header.write_text('/* local edit */\n')
        self.script('fetch-lvgl.sh', False, 'locally modified')
        self.assertEqual(header.read_text(), '/* local edit */\n')
        self.run_command(['git', '-C', str(self.checkout), 'add', 'lvgl.h'])
        self.script('fetch-lvgl.sh', False, 'locally modified')
        self.run_command(['git', '-C', str(self.checkout), 'reset', '--hard', 'HEAD'])
        extra = self.checkout / 'local.c'
        extra.write_text('/* untracked local source */\n')
        self.script('fetch-lvgl.sh', False, 'locally modified')
        self.assertTrue(extra.exists())

    def test_invalid_pin_and_tag_override_cannot_silently_change_version(self):
        for value in ('', 'v9.5.0', self.pinned[:12], 'x' * 40):
            with self.subTest(value=value):
                self.pin.write_text(value + '\n')
                self.script('fetch-lvgl.sh', False)
                self.assertFalse(self.checkout.exists())
        self.pin.write_text(self.pinned + '\n')
        self.env['LVGL_VERSION'] = 'master'
        self.script('fetch-lvgl.sh', False, 'LVGL_VERSION no longer selects a tag')
        self.assertFalse(self.checkout.exists())

    def test_failed_fetch_does_not_publish_partial_checkout(self):
        self.pin.write_text('f' * 40 + '\n')
        self.script('fetch-lvgl.sh', False)
        self.assertFalse(self.checkout.exists())
        self.assertEqual(list((self.root / 'third_party').glob('.lvgl-fetch.*')), [])


class LibmodbusSources(SourceFixture):
    def setUp(self):
        super().setUp()
        self.upstream = self.root / 'release.tar.gz'
        with tarfile.open(str(self.upstream), 'w:gz') as archive:
            for name, contents in [('configure', b'#!/bin/sh\nexit 0\n'),
                                   ('src/modbus.c', b'/* official source fixture */\n')]:
                entry = tarfile.TarInfo('libmodbus-3.1.12/' + name)
                entry.size = len(contents)
                entry.mode = 0o755 if name == 'configure' else 0o644
                archive.addfile(entry, io.BytesIO(contents))
        self.digest = hashlib.sha256(self.upstream.read_bytes()).hexdigest()
        self.manifest = self.root / 'third_party/download/SHA256SUMS'
        self.manifest.write_text('libmodbus 3.1.12 {}\n'.format(self.digest))
        self.env['LIBMODBUS_URL'] = self.upstream.as_uri()
        self.build = self.root / 'build/libmodbus-3.1.12'
        self.cached_archive = self.build / 'libmodbus-3.1.12.tar.gz'
        self.source = self.build / 'src/libmodbus-3.1.12'

    def assert_no_partial_files(self):
        self.assertEqual(list(self.build.glob('.libmodbus-download.*')), [])
        self.assertEqual(list((self.build / 'src').glob('.libmodbus-unpack.*')), [])

    def test_fresh_and_cached_sources_match_verified_archive(self):
        self.script('prepare-libmodbus-sources.sh', message=self.digest)
        self.assertEqual(self.cached_archive.read_bytes(), self.upstream.read_bytes())
        configure = self.source / 'configure'
        before = configure.stat().st_mtime_ns
        self.script('prepare-libmodbus-sources.sh', message=self.digest)
        self.assertEqual(configure.stat().st_mtime_ns, before)
        self.assert_no_partial_files()

    def test_bundled_release_source_is_verified_without_a_download(self):
        self.env.pop('LIBMODBUS_URL')
        bundled = self.root / 'third_party/download/libmodbus-3.1.12.tar.gz'
        shutil.copyfile(str(self.upstream), str(bundled))
        commands = self.root / 'commands'
        commands.mkdir()
        for name in ('curl', 'wget'):
            tool = commands / name
            tool.write_text('#!/bin/sh\necho unexpected-network >&2\nexit 99\n')
            tool.chmod(0o755)
        self.env['PATH'] = str(commands) + os.pathsep + self.env['PATH']
        self.script('prepare-libmodbus-sources.sh', message=self.digest)
        self.assertEqual(self.cached_archive.read_bytes(), bundled.read_bytes())

    def test_corrupt_bundled_source_is_not_published(self):
        self.env.pop('LIBMODBUS_URL')
        bundled = self.root / 'third_party/download/libmodbus-3.1.12.tar.gz'
        bundled.write_bytes(b'corrupted bundled source')
        self.script('prepare-libmodbus-sources.sh', False, 'Checksum mismatch')
        self.assertFalse(self.cached_archive.exists())
        self.assertFalse(self.source.exists())
        self.assertEqual(bundled.read_bytes(), b'corrupted bundled source')
        self.assert_no_partial_files()

    def test_bad_download_is_not_published_or_extracted(self):
        self.upstream.write_bytes(b'wrong download')
        self.script('prepare-libmodbus-sources.sh', False, 'Checksum mismatch')
        self.assertFalse(self.cached_archive.exists())
        self.assertFalse(self.source.exists())
        self.assert_no_partial_files()

    def test_failed_download_does_not_leave_a_cache_entry(self):
        self.upstream.unlink()
        self.script('prepare-libmodbus-sources.sh', False)
        self.assertFalse(self.cached_archive.exists())
        self.assertFalse(self.source.exists())
        self.assert_no_partial_files()

    def test_existing_sources_cannot_bypass_bad_archive(self):
        self.script('prepare-libmodbus-sources.sh')
        original = (self.source / 'configure').read_bytes()
        self.cached_archive.write_bytes(b'corrupted cached archive')
        self.script('prepare-libmodbus-sources.sh', False, 'Checksum mismatch')
        self.assertEqual((self.source / 'configure').read_bytes(), original)
        self.assertEqual(self.cached_archive.read_bytes(), b'corrupted cached archive')
        self.assert_no_partial_files()

    def test_changed_source_cache_is_rejected_without_overwriting(self):
        self.script('prepare-libmodbus-sources.sh')
        source = self.source / 'src/modbus.c'
        source.write_text('/* preserve this edit */\n')
        self.script('prepare-libmodbus-sources.sh', False, 'source cache differs')
        self.assertEqual(source.read_text(), '/* preserve this edit */\n')
        self.assert_no_partial_files()

    def test_existing_uncertified_sources_are_compared_to_archive(self):
        self.source.mkdir(parents=True)
        (self.source / 'configure').write_text('#!/bin/sh\nexit 0\n')
        (self.source / 'src').mkdir()
        (self.source / 'src/modbus.c').write_text('/* official source fixture */\n')
        self.script('prepare-libmodbus-sources.sh', message=self.digest)
        self.assert_no_partial_files()

    def test_missing_duplicate_or_invalid_checksum_is_rejected(self):
        for entry in ('', 'libmodbus 3.1.12 bad\n',
                      'libmodbus 3.1.12 {}\n'.format(self.digest) * 2):
            with self.subTest(entry=entry):
                self.manifest.write_text(entry)
                self.script('prepare-libmodbus-sources.sh', False, 'invalid libmodbus checksum')
                self.assertFalse(self.cached_archive.exists())
        self.manifest.write_text('libmodbus 3.1.12 {}\n'.format(self.digest))
        self.env['LIBMODBUS_VERSION'] = '3.1.11'
        self.script('prepare-libmodbus-sources.sh', False, 'invalid libmodbus checksum')
        self.assertFalse((self.root / 'build/libmodbus-3.1.11').exists())

    def test_local_and_ci_entrypoints_reject_bad_archive_before_building(self):
        self.build.mkdir(parents=True)
        self.cached_archive.write_bytes(b'corrupted cached archive')
        commands = self.root / 'commands'
        commands.mkdir()
        for name, body in {
            'make': 'printf "%s\\n" "$*" >> "$D6_MAKE_LOG"\n',
            'docker': 'touch "$D6_DOCKER_LOG"\nexit 99\n',
            'uname': 'echo x86_64\n',
            'arm-openwrt-linux-muslgnueabi-gcc': 'echo arm-openwrt-linux-muslgnueabi\n',
        }.items():
            path = commands / name
            path.write_text('#!/bin/sh\n' + body)
            path.chmod(0o755)
        (self.root / SCRIPTS / 'prepare-wss-sources.sh').write_text('#!/bin/sh\nexit 0\n')
        self.env['PATH'] = str(commands) + os.pathsep + self.env['PATH']
        self.env['D6_MAKE_LOG'] = str(self.root / 'make.log')
        self.env['D6_DOCKER_LOG'] = str(self.root / 'docker.log')
        self.script('build-libmodbus.sh', False, 'Checksum mismatch')
        self.assertFalse((self.root / 'docker.log').exists())
        for mode in ('prepare-host', 'prepare-arm', 'arm'):
            with self.subTest(mode=mode):
                self.script('local-checks.sh', False, 'Checksum mismatch', [mode])
        calls = (self.root / 'make.log').read_text().splitlines()
        self.assertEqual(calls, ['fetch-lvgl', 'fetch-lvgl'])
        self.assertFalse(self.source.exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)

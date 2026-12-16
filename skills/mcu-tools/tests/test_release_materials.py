#!/usr/bin/env python3
"""Verify release failures preserve files and relinking uses only bundled inputs."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest

from project_test_paths import PATH_ROOT as ROOT
spec = importlib.util.spec_from_file_location(
    'release_materials', str(ROOT / '.agents/skills/mcu-tools/scripts/release_materials.py'))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class Fixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='wash release ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        return path


class MetadataTests(Fixture):
    def setUp(self):
        super().setUp()
        self.manifest = json.loads((ROOT / release.MANIFEST).read_text())
        names = [str(release.MANIFEST), 'config/tina-toolchain.lock',
                 'third_party/lvgl.commit', 'third_party/download/SHA256SUMS',
                 'third_party/cjson/cJSON.c', 'third_party/cjson/cJSON.h',
                 'third_party/sqlite/sqlite3.c', 'third_party/sqlite/sqlite3.h']
        names += self.manifest['vendored_checksums']
        names += [item['path'] for item in self.manifest['archives'] + self.manifest['patches']]
        names += [notice['path'] for item in self.manifest['components'] for notice in item['notices']]
        for name in names:
            destination = self.root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(ROOT / name), str(destination))

    def test_actual_inventory_and_copied_license_texts_pass(self):
        result = release.check_metadata(self.root)
        self.assertEqual(len(result['components']), 14)

    def test_toolchain_archive_cannot_describe_a_different_image_or_platform(self):
        for key, replacement in (('manifest_digest', 'sha256:' + '0' * 64),
                                 ('platform', 'linux/amd64')):
            original = self.manifest['toolchain']['image_archive'][key]
            self.manifest['toolchain']['image_archive'][key] = replacement
            self.write(str(release.MANIFEST), json.dumps(self.manifest))
            with self.assertRaisesRegex(ValueError, 'archive differs from the pinned'):
                release.check_metadata(self.root)
            self.manifest['toolchain']['image_archive'][key] = original

    def test_missing_license_is_rejected(self):
        (self.root / 'third_party/licenses/font-awesome.txt').unlink()
        with self.assertRaisesRegex(ValueError, 'Missing required file'):
            release.check_metadata(self.root)

    def test_license_hash_edit_cannot_hide_a_changed_source_notice(self):
        component = next(item for item in self.manifest['components'] if item['id'] == 'cjson')
        notice = component['notices'][0]
        self.write(notice['path'], 'replacement notice\n')
        notice['sha256'] = release.sha256(self.root / notice['path'])
        self.write(str(release.MANIFEST), json.dumps(self.manifest))
        with self.assertRaisesRegex(ValueError, 'differs from original source'):
            release.check_metadata(self.root)

    def test_corrupt_source_archive_is_rejected(self):
        self.write('third_party/download/libmodbus-3.1.12.tar.gz', 'damaged archive')
        with self.assertRaisesRegex(ValueError, 'Checksum mismatch'):
            release.check_metadata(self.root)

    def test_changed_patch_and_vendored_source_are_rejected(self):
        for name in ('third_party/patches/libwebsockets-4.3.3-mbedtls-3.6.patch',
                     'third_party/cjson/cJSON.c', 'third_party/sqlite/sqlite3.c'):
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_bytes()
                path.write_bytes(original + b'\n/* local change */\n')
                with self.assertRaisesRegex(ValueError, 'Checksum mismatch'):
                    release.check_metadata(self.root)
                path.write_bytes(original)

    def test_dependency_inventory_cannot_drop_a_component(self):
        self.manifest['components'] = [item for item in self.manifest['components']
                                       if item['id'] != 'tlsf']
        self.write(str(release.MANIFEST), json.dumps(self.manifest))
        with self.assertRaisesRegex(ValueError, 'inventory is incomplete'):
            release.check_metadata(self.root)


class ArchiveTests(Fixture):
    def make_archive(self, members):
        path = self.root / 'source.tar.gz'
        with tarfile.open(str(path), 'w:gz') as archive:
            for name, data, link in members:
                member = tarfile.TarInfo(name)
                if link is None:
                    member.size = len(data)
                    archive.addfile(member, io.BytesIO(data))
                else:
                    member.type = tarfile.SYMTYPE
                    member.linkname = link
                    archive.addfile(member)
        return path

    def test_safe_source_symlink_is_preserved(self):
        archive = self.make_archive([('lib/index.html', b'content', None),
                                     ('lib/link.html', b'', 'index.html')])
        destination = self.root / 'unpacked'
        destination.mkdir()
        release.safe_extract(archive, destination, 'lib')
        self.assertEqual((destination / 'lib/link.html').read_bytes(), b'content')

    def test_escape_and_symlink_parent_members_fail_before_extraction(self):
        cases = [[('lib/../outside', b'bad', None)],
                 [('lib/link', b'', '../../outside')],
                 [('lib/link', b'', 'target'), ('lib/link/child', b'bad', None)]]
        for members in cases:
            with self.subTest(members=members):
                archive = self.make_archive(members)
                destination = self.root / 'unpacked'
                destination.mkdir(exist_ok=True)
                with self.assertRaises(ValueError):
                    release.safe_extract(archive, destination, 'lib')
                self.assertEqual(list(destination.iterdir()), [])

    def test_runtime_database_is_excluded_but_current_project_sources_are_kept(self):
        files = {'Makefile': '', 'LICENSE': 'license', str(release.MANIFEST): '{}',
                 'config/product-profile.json': json.dumps({'paths': {'project': 'flexem-projects/current'}}),
                 'flexem-projects/current/HMI/page.wcfg': 'source',
                 'flexem-projects/current/temp/disk/database.db': 'runtime data',
                 'flexem-projects/unrelated/HMI/page.wcfg': 'other product',
                 'src/main.c': 'int main(void) { return 0; }'}
        for name, data in files.items():
            self.write(name, data)
        env = os.environ.copy()
        env['GIT_CONFIG_NOSYSTEM'] = '1'
        env['GIT_CONFIG_GLOBAL'] = os.devnull
        for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE'):
            env.pop(key, None)
        subprocess.check_call(['git', 'init', '-q'], cwd=str(self.root), env=env)
        subprocess.check_call(['git', 'add', '.'], cwd=str(self.root), env=env)
        names = release.source_files(self.root)
        self.assertIn('flexem-projects/current/HMI/page.wcfg', names)
        self.assertNotIn('flexem-projects/current/temp/disk/database.db', names)
        self.assertNotIn('flexem-projects/unrelated/HMI/page.wcfg', names)
        self.write('src/not-yet-tracked.c', 'new source')
        with self.assertRaisesRegex(ValueError, 'Untracked release source'):
            release.source_files(self.root)


class LinkInputTests(Fixture):
    def setUp(self):
        super().setUp()
        header = bytearray(52)
        header[:6] = b'\x7fELF\x01\x01'
        struct.pack_into('<H', header, 18, 40)
        struct.pack_into('<I', header, 36, 0x5000400)
        self.header = bytes(header)
        self.names = set()
        self.image = 'registry.invalid/tina@sha256:' + 'a' * 64
        self.write('config/tina-toolchain.lock', 'image ' + self.image + '\nplatform linux/amd64\n')
        self.manifest = {'toolchain': {'lock': 'config/tina-toolchain.lock',
                         'target': 'arm-openwrt-linux-muslgnueabi', 'compiler_version': '6.4.1',
                         'runtime_sha256': {'libc.a': '1' * 64, 'libgcc.a': '2' * 64}}}
        metadata = 'image ' + self.image + '\nplatform linux/amd64\ntarget arm-openwrt-linux-muslgnueabi\ncompiler_version 6.4.1\nlibc.a ' + '1' * 64 + '\nlibgcc.a ' + '2' * 64 + '\n'
        self.write(str(release.INPUTS / 'toolchain.txt'), metadata)
        for binary in release.BINARIES:
            paths = ['objects/' + binary + '.o']
            if binary != 'washctl':
                paths.append(release.MODBUS_LIBRARY)
            for path in paths:
                self.write(path, 'fixture link input')
                self.names.add(path)
            filename = str(release.INPUTS / (binary + '.inputs'))
            self.write(filename, '\n'.join(paths) + '\n')
            self.write('build/' + binary, self.header)
            self.names.update((filename, 'build/' + binary))
        self.write('third_party/cjson/cJSON.h', 'fixture header')
        self.write(str(release.INPUTS / 'link.args'), '-static\n-s\n-Wl,-z,noexecstack\n-lm\n-lpthread\n')
        self.names.update(('third_party/cjson/cJSON.h', str(release.INPUTS / 'link.args')))
        self.seal()

    def seal(self):
        self.write(str(release.INPUTS / 'SHA256SUMS'), ''.join(
            '{}  {}\n'.format(release.sha256(self.root / name), name) for name in sorted(self.names)))

    def test_complete_link_receipt_passes(self):
        inputs, args, toolchain = release.read_link_inputs(self.root, self.manifest)
        self.assertEqual(set(inputs), set(release.BINARIES))
        self.assertIn('-static', args)
        self.assertEqual(toolchain['image'], self.image)

    def test_missing_object_and_changed_binary_are_rejected(self):
        path = self.root / 'objects/washd.o'
        path.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing required file'):
            release.read_link_inputs(self.root, self.manifest)
        self.write('objects/washd.o', 'fixture link input')
        self.write('build/wash-panel', self.header + b'changed')
        with self.assertRaisesRegex(ValueError, 'Checksum mismatch'):
            release.read_link_inputs(self.root, self.manifest)

    def test_unreviewed_runtime_or_link_options_are_rejected(self):
        self.manifest['toolchain']['runtime_sha256']['libc.a'] = '3' * 64
        with self.assertRaisesRegex(ValueError, 'runtime differs'):
            release.read_link_inputs(self.root, self.manifest)
        self.manifest['toolchain']['runtime_sha256']['libc.a'] = '1' * 64
        self.write(str(release.INPUTS / 'link.args'), '-shared\n')
        self.seal()
        with self.assertRaisesRegex(ValueError, 'linker settings changed'):
            release.read_link_inputs(self.root, self.manifest)

    def test_host_binary_or_dynamic_loader_is_rejected(self):
        for machine, loader in ((62, False), (40, True)):
            header = bytearray(self.header)
            struct.pack_into('<H', header, 18, machine)
            if loader:
                struct.pack_into('<I', header, 28, 52)
                struct.pack_into('<HH', header, 42, 32, 1)
                header += struct.pack('<I', 3) + bytes(28)
            self.write('build/washd', bytes(header))
            self.seal()
            with self.assertRaises(ValueError):
                release.read_link_inputs(self.root, self.manifest)

    def test_existing_release_directory_is_preserved(self):
        path = self.write('existing/keep.txt', 'previous release')
        with self.assertRaisesRegex(ValueError, 'Output already exists'):
            release.package(self.root, path.parent)
        self.assertEqual(path.read_text(), 'previous release')


class RelinkScriptTests(Fixture):
    def test_relocated_bundle_and_replacement_library_preserve_literal_arguments(self):
        bundle = self.root / 'moved bundle'
        (bundle / 'relink').mkdir(parents=True)
        original = self.write('moved bundle/bin/wash-panel', 'original binary')
        object_name = 'objects/with spaces $(touch escaped).o'
        inputs = {binary: [object_name] + ([release.MODBUS_LIBRARY] if binary != 'washctl' else [])
                  for binary in release.BINARIES}
        script = bundle / 'relink.sh'
        script.write_text(release.relink_script(inputs, ['-static']))
        compiler = self.write('compiler', '''#!/usr/bin/env python3
import json, os, pathlib, sys
with open(os.environ['RELINK_FIXTURE_LOG'], 'a') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
pathlib.Path(sys.argv[sys.argv.index('-o') + 1]).write_text('linked fixture')
''')
        compiler.chmod(0o755)
        log = self.root / 'compiler.jsonl'
        replacement = self.root / 'changed library $(touch escaped).a'
        replacement.write_text('replacement')
        env = os.environ.copy()
        env.update({'CC': str(compiler), 'RELINK_FIXTURE_LOG': str(log)})
        output = bundle / 'new output'
        subprocess.check_call(['sh', str(script), str(replacement), str(output)], env=env)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(len(calls), 4)
        self.assertTrue(all(object_name in call for call in calls))
        self.assertEqual(sum(str(replacement) in call for call in calls), 3)
        self.assertFalse((bundle / 'relink/escaped').exists())
        self.assertEqual(original.read_text(), 'original binary')
        result = subprocess.run(['sh', str(script), str(replacement), str(output)], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(log.read_text().splitlines()), 4)


if __name__ == '__main__':
    unittest.main()

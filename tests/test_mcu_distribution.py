"""Offline installation checks. No MCU checkout, Docker or device required."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'skills/mcu-tools'
ENTRY = Path('.agents/skills/mcu-tools')
DOCTOR = SOURCE / 'scripts/mcu_project.py'


class McuDistribution(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.env = dict(PATH='/usr/bin:/bin', PYTHONDONTWRITEBYTECODE='1', ADB_SERIAL='')
        self.a = self.project('A project')

    def invoke(self, *args, cwd=None, success=True):
        result = subprocess.run(args, cwd=cwd or self.root, env=self.env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode == 0, success, result.stderr or result.stdout)
        return result

    def project(self, name, embedded=False):
        root = self.root / name
        (root / 'config').mkdir(parents=True)
        (root / 'Makefile').write_text(f'S={ENTRY}/scripts\nT={ENTRY}/tests\n')
        paths = {'project': 'config'}
        for key in ('model bindings extract_csv map_csv approvals_csv write_review '
                    'ui_header ui_source points_header points_source').split():
            paths[key] = name + '-' + key
            (root / paths[key]).touch()
        profile = dict(version=1, languages=['zh', 'en', 'es'], resolution=[1024, 600],
                       paths=paths, inventory={})
        (root / 'config/product-profile.json').write_text(json.dumps(profile))
        (root / 'config/tina-toolchain.lock').write_text(
            'image sha256:' + ('b' if name == 'B' else 'a') * 64 + '\nplatform linux/arm64\n')
        if embedded:
            shutil.copytree(SOURCE, root / ENTRY)
        else:
            self.invoke(sys.executable, ROOT / 'scripts/install.py', 'mcu-tools',
                        '--dest', (root / ENTRY).parent)
        return root

    def test_checkout_selection(self):
        b = self.project('B')
        for root, mode in [(self.a, 'linked'), (self.project('copy', True), 'embedded')]:
            scripts = root / ENTRY / 'scripts'
            info = self.invoke(sys.executable, scripts / 'mcu_project.py', '--repo', root)
            self.assertEqual(json.loads(info.stdout)['mode'], mode)
            model = self.invoke(sys.executable, scripts / 'product_profile.py', '--path', 'model', cwd=b)
            self.assertEqual(model.stdout.strip(), root.name + '-model')
            lock = self.invoke('/bin/sh', scripts / 'run-tina-container.sh', '--print', cwd=b)
            self.assertIn('sha256:' + 'a' * 64, lock.stdout)

    def test_bad_checkout_never_uses_neighbor(self):
        b = self.project('B')
        (self.a / 'A project-model').unlink()
        info = self.invoke(sys.executable, DOCTOR, '--repo', self.a, success=False)
        self.assertEqual(json.loads(info.stdout)['missing_inputs'], ['model'])
        (self.a / 'Makefile').unlink()
        scripts = self.a / ENTRY / 'scripts'
        self.invoke(sys.executable, scripts / 'product_profile.py', '--path', 'model', cwd=b, success=False)
        self.invoke('/bin/sh', scripts / 'run-tina-container.sh', '--print', cwd=b, success=False)

    def test_incomplete_nested_project_and_global_copy(self):
        nested = self.project('nested')
        nested = nested.rename(self.a / 'nested')
        for root in (nested, self.project('home', True)):
            (root / 'Makefile').unlink()
            scripts = root / ENTRY / 'scripts'
            self.invoke(sys.executable, scripts / 'product_profile.py', '--path', 'model', success=False)
            self.invoke('/bin/sh', scripts / 'run-tina-container.sh', '--print', success=False)
            (root / 'verify-relink.sh').touch()
            self.invoke('/bin/sh', scripts / 'run-tina-container.sh', '--print')
            self.invoke('/bin/sh', scripts / 'probe-device.sh', success=False)

    def test_existing_copy_preserved(self):
        root = self.project('copy', True)
        info = self.invoke(sys.executable, DOCTOR, '--repo', root)
        self.assertEqual(json.loads(info.stdout)['mode'], 'project-copy')
        self.invoke(sys.executable, ROOT / 'scripts/install.py', 'mcu-tools',
                    '--dest', (root / ENTRY).parent, success=False)
        self.assertFalse((root / ENTRY).is_symlink())
        (root / ENTRY / 'scripts/project-root.sh').unlink()
        info = self.invoke(sys.executable, DOCTOR, '--repo', root, success=False)
        self.assertIn('scripts/project-root.sh', json.loads(info.stdout)['missing_tools'])

    def test_no_default_device(self):
        for script in ('probe-device.sh', 'deploy-adb.sh', 'deploy-stack-adb.sh',
                       'install-persistent-adb.sh'):
            result = self.invoke('/bin/sh', self.a / ENTRY / 'scripts' / script, success=False)
            self.assertIn('ADB_SERIAL', result.stderr)

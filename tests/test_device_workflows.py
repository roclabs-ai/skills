"""Check the public workflow boundaries independently of product repositories."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INSTALL = [sys.executable, ROOT / 'scripts/install.py']


class Workflows(unittest.TestCase):
    def test_catalog_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'skills'
            result = subprocess.run([*INSTALL, '--list', '--dest', dest], check=True,
                                    capture_output=True, text=True)
            core, optional = [set(row.split()[1:]) for row in result.stdout.splitlines()]
            available = {p.parent.name for p in (ROOT / 'skills').glob('*/SKILL.md')}
            self.assertEqual(optional, available & {'eli5', 'azure-speech'})
            self.assertEqual(core, available - optional)
            self.assertFalse(dest.exists())
            for retired in ('embedded-qt', 'roc-simulator', 'device-resource-check',
                            'device-autostart', 'device-upgrade-check', 'create-plan', 'model-knowledge-check', 'agents', 'ui-review',
                            'frontend-design-directions', 'device-storage-check',
                            'device-performance-check', 'device-network-check',
                            'device-recovery-check', 'mqtt-check', 'api-integration-check'):
                self.assertNotIn(retired, available)

    def test_merged_references_and_generic_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, refs in [('ui-design', ('review', 'design-directions')),
                               ('debug-verify', ('network-diagnostics', 'interruption-recovery',
                                                 'mqtt-diagnostics', 'http-api-diagnostics',
                                                 'performance', 'storage')),
                               ('engineering-review', ('boundaries',)),
                               ('source-delivery', ('build',)),
                               ('release-check', ('pre-release', 'post-release', 'rollback')),
                               ('qt-development', ()), ('simulator-integration', ())]:
                subprocess.run([*INSTALL, name, '--dest', tmp], check=True, capture_output=True)
                root = Path(tmp) / name
                entry = (root / 'SKILL.md').read_text()
                self.assertFalse((root / 'scripts').exists())
                for ref in refs:
                    path = f'references/{ref}.md'
                    self.assertIn(f']({path})', entry)
                    self.assertTrue((root / path).read_text().startswith('# '))

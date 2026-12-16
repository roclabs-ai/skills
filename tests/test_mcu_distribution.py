"""Verify the shared workflow installs without any particular firmware tree."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class McuDistribution(unittest.TestCase):
    def test_shared_workflow_keeps_project_files_local(self):
        with tempfile.TemporaryDirectory() as folder:
            for label, marker in [('board A', 'CMakeLists.txt'), ('board B', 'Makefile')]:
                project = Path(folder) / label
                tools = project / 'tools'
                tools.mkdir(parents=True)
                (tools / 'build.sh').write_text(label)
                (project / marker).touch()
                dest = project / '.agents/skills'
                command = [sys.executable, ROOT / 'scripts/install.py', 'mcu-tools', '--dest', dest]
                for _ in range(2):
                    subprocess.run(command, cwd=project, check=True, capture_output=True)
                entry = dest / 'mcu-tools'
                self.assertEqual(entry.resolve(), ROOT / 'skills/mcu-tools')
                self.assertTrue((entry / 'SKILL.md').is_file())
                self.assertEqual((tools / 'build.sh').read_text(), label)
                self.assertEqual((project / marker).read_bytes(), b'')

    def test_existing_project_tools_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            entry = Path(folder) / 'mcu-tools'
            entry.mkdir()
            (entry / 'SKILL.md').write_text('project version')
            result = subprocess.run([sys.executable, ROOT / 'scripts/install.py', 'mcu-tools',
                                     '--dest', folder], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((entry / 'SKILL.md').read_text(), 'project version')

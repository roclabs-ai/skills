import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DistributionTest(unittest.TestCase):
    def test_install_and_migrate(self):
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory).resolve() / "project with spaces" / ".agents/skills"
            name = "embedded-linux-sdk"
            target = dest / name
            source = ROOT / "skills" / name
            cmd = [sys.executable, str(ROOT / "scripts/install.py"), name, "--dest", str(dest)]
            for _ in range(2):
                subprocess.run(cmd, check=True)
                self.assertEqual(target.resolve(), source)
            target.unlink()
            old = dest / "old"
            old.mkdir()
            target.symlink_to("old")
            for options in ([], ["--replace-link-from", str(source)]):
                self.assertNotEqual(subprocess.run(cmd + options, capture_output=True).returncode, 0)
                self.assertEqual(target.resolve(), old)
            migrate = cmd + ["--replace-link-from", str(old)]
            subprocess.run(migrate, check=True)
            self.assertEqual(target.resolve(), source)
            self.assertTrue(old.is_dir())
            target.unlink()
            target.mkdir()
            self.assertNotEqual(subprocess.run(migrate, capture_output=True).returncode, 0)
            self.assertFalse(target.is_symlink())

    def test_shared_updates_and_broken_link(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            repo = base / "repo"
            shutil.copytree(ROOT / "skills", repo / "skills")
            shutil.copytree(ROOT / "scripts", repo / "scripts")
            name = "embedded-linux-sdk"
            cmd = [sys.executable, str(repo / "scripts/install.py"), name, "--dest"]
            for dest in (base / "one", base / "two"):
                subprocess.run(cmd + [str(dest)], check=True)
            (repo / "skills" / name / "SKILL.md").write_text("updated")
            for dest in (base / "one", base / "two"):
                self.assertEqual((dest / name / "SKILL.md").read_text(), "updated")
            broken = base / "three" / name
            broken.parent.mkdir()
            broken.symlink_to("missing")
            self.assertNotEqual(subprocess.run(cmd + [str(broken.parent)], capture_output=True).returncode, 0)
            self.assertEqual(broken.resolve(), (broken.parent / "missing").resolve())

    def test_references(self):
        for entry in (ROOT / "skills").glob("*/SKILL.md"):
            self.assertIn(f"name: {entry.parent.name}\n", entry.read_text())
            for doc in entry.parent.rglob("*.md"):
                for link in re.findall(r'\]\(([^)#]+\.md)\)', doc.read_text()):
                    if "://" not in link:
                        self.assertTrue((doc.parent / link).is_file(), link)

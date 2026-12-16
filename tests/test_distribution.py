import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DistributionTest(unittest.TestCase):
    def test_standalone_sdk_check(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            skill = base / "copied skill"
            shutil.copytree(ROOT / "skills/embedded-linux-sdk", skill)
            manifest = skill / "scripts/sdk.sha256"
            self.assertIn("sdk", [line.split(maxsplit=1)[1] for line in manifest.read_text().splitlines()])
            sdk = base / "sample SDK"
            sdk.mkdir()
            entry = sdk / "sdk"
            entry.write_text("#!/bin/sh\nexit 0\n")
            entry.chmod(0o755)
            digest = hashlib.sha256(entry.read_bytes()).hexdigest()
            manifest.write_text(f"{digest}  sdk\n")
            dpctl = base / "dpctl"
            dpctl.write_text("#!/bin/sh\necho --probe\n")
            dpctl.chmod(0o755)
            env = dict(os.environ, PATH=str(base) + os.pathsep + os.environ["PATH"])
            cmd = ["sh", str(skill / "scripts/check-sdk.sh"), str(sdk)]
            subprocess.run(cmd, cwd=base, env=env, check=True, capture_output=True)
            entry.write_text("#!/bin/sh\nexit 1\n")
            result = subprocess.run(cmd, cwd=base, env=env, capture_output=True)
            self.assertNotEqual(result.returncode, 0)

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

    def test_catalog_matches_installable_skills(self):
        entries = (ROOT / "skills").glob("*/SKILL.md")
        names = sorted(entry.parent.name for entry in entries)
        catalog = re.findall(r"^\| \[([^]]+)\]\(skills/([^/]+)/SKILL\.md\)",
                             (ROOT / "README.md").read_text(), re.MULTILINE)
        self.assertEqual(sorted(catalog), [(name, name) for name in names])

    def test_references(self):
        for entry in (ROOT / "skills").glob("*/SKILL.md"):
            self.assertIn(f"name: {entry.parent.name}\n", entry.read_text())
            for doc in entry.parent.rglob("*.md"):
                for link in re.findall(r'\]\(([^)#]+\.md)\)', doc.read_text()):
                    if "://" not in link:
                        target = (doc.parent / link).resolve()
                        self.assertIn(entry.parent.resolve(), target.parents, (doc, link))
                        self.assertTrue(target.is_file(), (doc, link))

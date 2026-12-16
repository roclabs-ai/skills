"""Paths shared by tests bundled in this checkout's mcu-tools skill."""
import os
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
from mcu_project import project_root

PATH_ROOT = project_root()
ROOT = str(PATH_ROOT)
SKILL = Path('.agents/skills/mcu-tools')
SCRIPTS = SKILL / 'scripts'
TESTS = SKILL / 'tests'
TOOLS = str(PATH_ROOT / SCRIPTS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)


def profile_path(key):
    """Resolve an input from this worktree's product profile, without writing it."""
    import product_profile
    return os.path.join(ROOT, product_profile.load(ROOT)['paths'][key])

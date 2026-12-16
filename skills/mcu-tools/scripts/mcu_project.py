"""Resolve a project installation without guessing a sibling checkout."""
import argparse
import json
import os
from pathlib import Path
import sys

SKILL = Path('.agents/skills/mcu-tools')
SOURCE = Path(__file__).resolve().parent.parent


def project_root():
    # Imported modules may have a physical __file__ even when the caller used
    # a project link. Prefer the explicit entry point over the working directory.
    entry = Path(os.path.abspath(sys.argv[0]))
    if entry.parent.parent.parts[-3:] == SKILL.parts:
        roots = (entry.parent.parent.parents[2],)
    else:
        cwd = Path.cwd()
        roots = (cwd,) + tuple(cwd.parents)
    for root in roots:
        installed = root / SKILL
        if installed.is_dir():
            if (installed.resolve() == SOURCE and (root / 'Makefile').is_file()
                    and (root / 'config/product-profile.json').is_file()):
                return root.resolve()
            break
    raise SystemExit('Run via .agents/skills/mcu-tools in the selected MCU project.')


def inspect(root):
    root = root.resolve()
    installed = root / SKILL
    if not (root / 'Makefile').is_file() or not (root / 'config/product-profile.json').is_file():
        raise ValueError('Expected MCU Makefile and config/product-profile.json')
    make = (root / 'Makefile').read_text(encoding='utf-8')
    if not all(str(SKILL / name) in make for name in ('scripts', 'tests')):
        raise ValueError('Makefile does not use the mcu-tools project layout')
    with (root / 'config/product-profile.json').open(encoding='utf-8') as handle:
        config = json.load(handle)
    keys = ('project', 'model', 'bindings', 'extract_csv', 'map_csv', 'approvals_csv',
            'write_review', 'ui_header', 'ui_source', 'points_header', 'points_source')
    missing = []
    for key in keys:
        value = config['paths'].get(key)
        if not isinstance(value, str) or not value:
            missing.append(key)
            continue
        path = Path(value)
        exists = (root / path).is_dir() if key == 'project' else (root / path).is_file()
        if path.is_absolute() or '..' in value.replace('\\', '/').split('/') or not exists:
            missing.append(key)
    if not installed.is_dir():
        mode = 'missing'
    elif installed.resolve() == SOURCE:
        mode = 'linked' if installed.is_symlink() else 'embedded'
    else:
        mode = 'project-copy'
    required = ['SKILL.md', 'scripts/product_profile.py', 'scripts/check_generated.py',
                'tests/project_test_paths.py']
    if mode in ('embedded', 'linked') or (installed / 'scripts/mcu_project.py').exists():
        required.extend(['scripts/mcu_project.py', 'scripts/project-root.sh'])
    missing_tools = [name for name in required if not (installed / name).is_file()]
    return dict(root=str(root), mode=mode, tools=str(installed.resolve()),
                missing_inputs=sorted(missing), missing_tools=missing_tools,
                ready=not missing and not missing_tools)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True, type=Path)
    args = parser.parse_args()
    try:
        report = inspect(args.repo)
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['ready'] else 1


if __name__ == '__main__':
    sys.exit(main())

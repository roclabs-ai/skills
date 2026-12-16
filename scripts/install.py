"""Link one skill into a user or project skills directory."""
import argparse
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "skills"
parser = argparse.ArgumentParser(description=__doc__)
optional = {"eli5", "azure-speech"}
names = sorted(p.name for p in root.iterdir() if (p / "SKILL.md").is_file())
parser.add_argument("name", nargs="?", choices=names)
parser.add_argument("--list", action="store_true", help="Show available skills without installing")
parser.add_argument("--dest", type=Path, default=Path.home() / ".agents/skills")
parser.add_argument("--replace-link-from", type=Path, help="Only replace a link to this exact directory")
args = parser.parse_args()
if args.list:
    if args.name or args.replace_link_from:
        parser.error("--list cannot install or replace a link")
    print("Core:", *[name for name in names if name not in optional])
    print("Optional:", *[name for name in names if name in optional])
    parser.exit()
if not args.name:
    parser.error("choose a skill or use --list")
source = root / args.name
dest = args.dest.expanduser().absolute()
dest.mkdir(parents=True, exist_ok=True)
target = dest / args.name
if target.is_symlink() and target.resolve() == source:
    print(f"Already linked: {target}")
elif target.is_symlink() and args.replace_link_from and target.resolve() == args.replace_link_from.expanduser().resolve():
    # Create the new link before switching, keeping the original on failure.
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=dest) as folder:
        new = Path(folder) / args.name
        new.symlink_to(source, target_is_directory=True)
        new.replace(target)
    print(f"Updated: {target} -> {source}")
elif target.is_symlink() or target.exists():
    parser.error(f"Existing installation preserved: {target} -> {target.resolve()}")
else:
    target.symlink_to(source, target_is_directory=True)
    print(f"Installed: {target} -> {source}")

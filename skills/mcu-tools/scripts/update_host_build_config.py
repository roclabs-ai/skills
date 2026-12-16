#!/usr/bin/env python3
"""Invalidate host objects when compiler flags change, without touching no-op builds."""
import argparse
import json
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output')
    for name in ('compiler', 'cppflags', 'cflags', 'ldflags', 'sqlite-flags'):
        parser.add_argument('--' + name, required=True)
    args = vars(parser.parse_args())
    path = Path(args.pop('output'))
    text = json.dumps(args, sort_keys=True, indent=2) + '\n'
    if path.exists() and path.read_text() == text:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(text)
    os.replace(str(temporary), str(path))


if __name__ == '__main__':
    main()

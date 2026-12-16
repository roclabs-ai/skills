#!/bin/sh
# Verify the pinned amalgamation without requiring Python in the cross container.
set -eu
. "$(dirname "$0")/project-root.sh"
ROOT=$MCU_PROJECT
cd "$ROOT/third_party/sqlite"
if command -v sha256sum >/dev/null 2>&1; then
    sha256sum -c SHA256SUMS
else
    shasum -a 256 -c SHA256SUMS
fi

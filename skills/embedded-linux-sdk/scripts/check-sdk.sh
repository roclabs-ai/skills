#!/bin/sh
# Check the SDK source baseline and the installed dpctl interface offline.
set -eu
here=$(CDPATH= cd "$(dirname "$0")" && pwd -P)
cd "${1:?Pass the embedded-linux-sdk root directory}"
test -x ./sdk || { echo 'Missing executable sdk' >&2; exit 1; }
if command -v shasum >/dev/null; then
    shasum -a 256 -c "$here/sdk.sha256"
else
    sha256sum -c "$here/sdk.sha256"
fi
dpctl --version
help=$(dpctl config resolve --help)
printf '%s\n' "$help" | grep -q -- '--probe' || { echo 'Missing dpctl --probe' >&2; exit 1; }
for command in 'build container' 'build platform-runtime' 'package prepare' 'package check' 'package release' package-app-arm init-app-config create-signing-key; do
    dpctl $command --help >/dev/null
done
echo 'SDK baseline and dpctl command checks passed.'

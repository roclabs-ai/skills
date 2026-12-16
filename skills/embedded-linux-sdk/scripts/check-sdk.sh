#!/bin/sh
# Check the SDK source baseline and the installed dpctl interface offline.
set -eu
here=$(CDPATH= cd "$(dirname "$0")" && pwd -P)
scope=${2-all}
case "$scope" in common|t113|t507|all) ;; *) echo 'Expected common, t113, t507 or all' >&2; exit 2;; esac
[ "$#" -le 2 ] || { echo 'Usage: check-sdk.sh SDK_ROOT [common|t113|t507|all]' >&2; exit 2; }
cd "${1:?Pass the embedded-linux-sdk root directory}"
test -x ./sdk || { echo 'Missing executable sdk' >&2; exit 1; }

# One manifest remains the source of truth. Select common files plus this board.
selected=$(awk -v scope="$scope" '
    NF == 0 { next }
    {
        board = "common"
        if ($2 ~ /^platforms\/t113\// || $2 ~ /^scripts\/(build-tina-qt-arm64-oci|t113-docker-build)\.sh$/) board = "t113"
        else if ($2 ~ /^platforms\/t507\//) board = "t507"
        else if ($2 == "images/SHA256SUMS") board = "images"
        if ($2 == "sdk") sdk = 1
        if ($2 == "platforms/" scope "/platform.json") platform = 1
        if (scope == "all" || board == "common" || board == scope) print
    }
    END { if (!sdk || ((scope == "t113" || scope == "t507") && !platform)) exit 1 }
' "$here/sdk.sha256") || { echo "Missing SDK baseline for $scope" >&2; exit 1; }
if command -v shasum >/dev/null; then
    printf '%s\n' "$selected" | shasum -a 256 -c -
else
    printf '%s\n' "$selected" | sha256sum -c -
fi
# Compare only selected image records. The full check also verifies the whole manifest.
check_images() {
    awk -v prefix="$1/" '
        index($2, prefix) == 1 {
            if (NR == FNR) { expected[$2] = $1; count++; seen = 1 }
            else {
                if (!($2 in expected) || expected[$2] != $1) exit 1
                delete expected[$2]
                count--
            }
        }
        END { if (count != 0 || !seen) exit 1 }
    ' "$here/images.sha256" images/SHA256SUMS || {
        echo "Missing or changed image records for $1" >&2
        exit 1
    }
}
case "$scope" in
    all) check_images t113; check_images t507 ;;
    t113|t507) check_images "$scope" ;;
esac
if [ "$scope" = common ] || [ "$scope" = t507 ]; then
    echo "SDK baseline passed ($scope)."
    exit 0
fi
dpctl --version
help=$(dpctl config resolve --help)
printf '%s\n' "$help" | grep -q -- '--probe' || { echo 'Missing dpctl --probe' >&2; exit 1; }
for command in 'build container' 'build platform-runtime' 'package prepare' 'package check' 'package release' package-app-arm init-app-config create-signing-key; do
    dpctl $command --help >/dev/null
done
echo 'SDK baseline and dpctl command checks passed.'

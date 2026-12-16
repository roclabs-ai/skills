#!/usr/bin/env sh
# Cross-build libmodbus 3.1.12 for TinaLinux ARMv7 musl.
# Reuse dpctl's selected container, or the pinned one for standalone relinking.

set -eu

. "$(dirname "$0")/project-root.sh"
ROOT_DIR=$MCU_PROJECT
case "${1:-}" in
  --in-container)
    id=${T113_BUILD_ID:-}
    case "$id" in *[!0-9a-f]*) id= ;; esac
    [ "${#id}" -eq 64 ] || { echo 'Expected a dpctl T113_BUILD_ID' >&2; exit 1; }
    DEPS_DIR=${DEPS_DIR:-"$ROOT_DIR/build/deps/t113/$id/libmodbus"}
    BUILD_DIR=${BUILD_DIR:-"$ROOT_DIR/build/deps/t113/$id/sources"}
    mount=$ROOT_DIR
    run_build() { "$@"; }
    ;;
  '')
    mount=/work
    run_build() { sh "$SCRIPT_DIR/run-tina-container.sh" "$@"; }
    ;;
  *) echo "Usage: $0 [--in-container]" >&2; exit 2 ;;
esac
VERSION=${LIBMODBUS_VERSION:-3.1.12}
DEPS_DIR=${DEPS_DIR:-"$ROOT_DIR/.deps/t113/libmodbus"}
BUILD_DIR=${BUILD_DIR:-"$ROOT_DIR/build/libmodbus-$VERSION"}
SRC_DIR="$BUILD_DIR/src"
for directory in "$BUILD_DIR" "$DEPS_DIR"; do
  case "$directory/" in
    "$ROOT_DIR/"*) ;;
    *) echo 'BUILD_DIR and DEPS_DIR must be absolute paths inside this checkout.' >&2; exit 1 ;;
  esac
  case "$directory/" in
    */../*|*/./*) echo "Use a normalized path: $directory" >&2; exit 1 ;;
  esac
done

echo "libmodbus version: $VERSION"
echo "install prefix:    $DEPS_DIR"

LIBMODBUS_VERSION="$VERSION" BUILD_DIR="$BUILD_DIR" \
  sh "$SCRIPT_DIR/prepare-libmodbus-sources.sh"
if [ "$mount" = "$ROOT_DIR" ]; then
  cmp "$ROOT_DIR/third_party/download/libmodbus-$VERSION.tar.gz" "$BUILD_DIR/libmodbus-$VERSION.tar.gz" ||
    { echo 'Bundled libmodbus archive differs from the verified cache' >&2; exit 1; }
fi
mkdir -p "$DEPS_DIR"

# Expand toolchain variables in the selected Linux environment.
# shellcheck disable=SC2016
run_build sh -c '
set -eu
CROSS=${CROSS_COMPILE:-arm-openwrt-linux-muslgnueabi-}
HOST=$("${CROSS}gcc" -dumpmachine)
[ "$HOST" = arm-openwrt-linux-muslgnueabi ] || { echo "Unexpected Tina target: $HOST" >&2; exit 1; }
SRC=$1
PREFIX=$2
BUILD=$3
# Do not propagate the parent projects make -B to the generated Autotools files.
unset MAKEFLAGS MFLAGS
mkdir -p "$BUILD"
scratch=$(mktemp -d "$BUILD/.compile.XXXXXX")
cleanup() { rm -rf "$scratch"; }
trap cleanup EXIT
cd "$scratch"
"$SRC/configure" \
  --host="$HOST" \
  --prefix="$PREFIX" \
  --enable-static \
  --disable-shared \
  --disable-tests \
  CC="${CROSS}gcc" \
  AR="${CROSS}ar" \
  RANLIB="${CROSS}ranlib" \
  STRIP="${CROSS}strip" \
  CFLAGS="-Os -pipe -fPIC" \
  LDFLAGS="-static"
make -j2
make install
"${CROSS}gcc" -dumpmachine
file "$PREFIX/lib/libmodbus.a"
' sh "$mount${SRC_DIR#"$ROOT_DIR"}/libmodbus-$VERSION" \
  "$mount${DEPS_DIR#"$ROOT_DIR"}" "$mount${BUILD_DIR#"$ROOT_DIR"}/build-arm"

mkdir -p "$DEPS_DIR/LICENSES"
if [ -f "$SRC_DIR/libmodbus-$VERSION/COPYING.LESSER" ]; then
  cp "$SRC_DIR/libmodbus-$VERSION/COPYING.LESSER" "$DEPS_DIR/LICENSES/LGPL-2.1.txt"
fi
if [ -f "$SRC_DIR/libmodbus-$VERSION/COPYING" ]; then
  cp "$SRC_DIR/libmodbus-$VERSION/COPYING" "$DEPS_DIR/LICENSES/COPYING"
fi
if [ -f "$SRC_DIR/libmodbus-$VERSION/LICENSE" ]; then
  cp "$SRC_DIR/libmodbus-$VERSION/LICENSE" "$DEPS_DIR/LICENSES/"
fi

cat > "$DEPS_DIR/README.md" <<EOF
# libmodbus $VERSION (TinaLinux ARMv7 musl)

Built by \`.agents/skills/mcu-tools/scripts/build-libmodbus.sh\`.

- Version: $VERSION
- Linkage: static (\`lib/libmodbus.a\`)
- License: LGPL-2.1-or-later (see \`LICENSES/\`)
- Headers: \`include/modbus/\`

Use the repository's \`make release-materials\` workflow to include the library
source, licenses and application link inputs with binary distributions.
EOF

echo "Installed libmodbus into $DEPS_DIR"
ls -la "$DEPS_DIR/lib" "$DEPS_DIR/include/modbus"

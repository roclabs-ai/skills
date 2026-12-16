#!/bin/sh
# Verify downloads and cached archives before preparing libmodbus source.
set -eu

. "$(dirname "$0")/project-root.sh"
ROOT_DIR=$MCU_PROJECT
VERSION=${LIBMODBUS_VERSION:-3.1.12}
case "$VERSION" in
    *[!0-9.]*|'') echo 'Invalid libmodbus version' >&2; exit 1 ;;
esac
BUILD_DIR=${BUILD_DIR:-"$ROOT_DIR/build/libmodbus-$VERSION"}
ARCHIVE="$BUILD_DIR/libmodbus-$VERSION.tar.gz"
SOURCE="$BUILD_DIR/src/libmodbus-$VERSION"
TARBALL_URL=${LIBMODBUS_URL:-"https://github.com/stephane/libmodbus/releases/download/v${VERSION}/libmodbus-${VERSION}.tar.gz"}
EXPECTED=$(awk -v version="$VERSION" '$1 == "libmodbus" && $2 == version { print $3 }' \
    "$ROOT_DIR/third_party/download/SHA256SUMS")
case "$EXPECTED" in
    *[!0-9a-f]*|'') echo "Missing or invalid libmodbus checksum for $VERSION" >&2; exit 1 ;;
esac
if [ "${#EXPECTED}" -ne 64 ]; then
    echo "Missing or invalid libmodbus checksum for $VERSION" >&2
    exit 1
fi

verify_archive() {
    if command -v sha256sum >/dev/null 2>&1; then
        actual=$(sha256sum "$1" | awk '{print $1}')
    else
        actual=$(shasum -a 256 "$1" | awk '{print $1}')
    fi
    if [ "$actual" != "$EXPECTED" ]; then
        echo "Checksum mismatch for $1: expected $EXPECTED, found $actual" >&2
        return 1
    fi
}

mkdir -p "$BUILD_DIR"
download=
unpack=
cleanup() {
    if [ -n "$download" ]; then rm -f "$download"; fi
    if [ -n "$unpack" ]; then rm -rf "$unpack"; fi
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

if [ ! -e "$ARCHIVE" ] && [ ! -L "$ARCHIVE" ]; then
    download=$(mktemp "$BUILD_DIR/.libmodbus-download.XXXXXX")
    bundled="$ROOT_DIR/third_party/download/libmodbus-$VERSION.tar.gz"
    if [ -z "${LIBMODBUS_URL:-}" ] && [ -f "$bundled" ]; then
        cp "$bundled" "$download"
    elif command -v curl >/dev/null 2>&1; then
        curl -L --fail --retry 2 -o "$download" "$TARBALL_URL"
    else
        wget -O "$download" "$TARBALL_URL"
    fi
    verify_archive "$download"
    mv "$download" "$ARCHIVE"
    download=
else
    # Do not let an existing source directory bypass archive verification.
    verify_archive "$ARCHIVE"
fi

mkdir -p "$BUILD_DIR/src"
unpack=$(mktemp -d "$BUILD_DIR/src/.libmodbus-unpack.XXXXXX")
tar -xzf "$ARCHIVE" -C "$unpack"
if [ ! -f "$unpack/libmodbus-$VERSION/configure" ]; then
    echo "Missing configure in libmodbus archive: $ARCHIVE" >&2
    exit 1
fi
if [ -e "$SOURCE" ] || [ -L "$SOURCE" ]; then
    if ! diff -qr "$unpack/libmodbus-$VERSION" "$SOURCE"; then
        echo "libmodbus source cache differs from the verified archive: $SOURCE; preserve or move it before preparing dependencies." >&2
        exit 1
    fi
else
    mv "$unpack/libmodbus-$VERSION" "$SOURCE"
fi
echo "Verified libmodbus $VERSION archive SHA-256: $EXPECTED"

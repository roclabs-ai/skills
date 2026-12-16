#!/bin/sh
# Run in the assembled bundle, inside its pinned toolchain container.
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname "$0")" && pwd -P)
cd "$ROOT"
WORK=$(mktemp -d "$ROOT/.relink-verification.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
trap 'exit 1' HUP INT TERM
if ! sha256sum -c SHA256SUMS > "$WORK/checksums.log" 2>&1; then
    cat "$WORK/checksums.log"
    exit 1
fi
sh "$ROOT/relink.sh" "$ROOT/relink/.deps/t113/libmodbus/lib/libmodbus.a" "$WORK/original"
for binary in wash-panel washd washctl modbus-diag; do
    cmp "$ROOT/bin/$binary" "$WORK/original/$binary"
done
echo 'Verified: all four programs relink byte-for-byte from the supplied inputs.'

tar -xzf "$ROOT/sources/libmodbus-3.1.12.tar.gz" -C "$WORK"
SOURCE="$WORK/libmodbus-3.1.12"
original='const unsigned int libmodbus_version_micro = LIBMODBUS_VERSION_MICRO;'
modified='const unsigned int libmodbus_version_micro = LIBMODBUS_VERSION_MICRO + 1;'
grep -Fq "$original" "$SOURCE/src/modbus.c"
sed "s/$original/$modified/" "$SOURCE/src/modbus.c" > "$WORK/modbus.c"
mv "$WORK/modbus.c" "$SOURCE/src/modbus.c"
grep -Fq "$modified" "$SOURCE/src/modbus.c"
mkdir "$WORK/library-build"
if ! (
    cd "$WORK/library-build"
    "$SOURCE/configure" --host=arm-openwrt-linux-muslgnueabi \
        --prefix="$WORK/library" --enable-static --disable-shared --disable-tests \
        CC=arm-openwrt-linux-muslgnueabi-gcc AR=arm-openwrt-linux-muslgnueabi-ar \
        RANLIB=arm-openwrt-linux-muslgnueabi-ranlib \
        CFLAGS='-Os -pipe -fPIC' LDFLAGS='-static'
    make -j2
    make install
) > "$WORK/rebuild.log" 2>&1; then
    cat "$WORK/rebuild.log"
    exit 1
fi
sh "$ROOT/relink.sh" "$WORK/library/lib/libmodbus.a" "$WORK/modified"
for binary in wash-panel washd modbus-diag; do
    if cmp -s "$ROOT/bin/$binary" "$WORK/modified/$binary"; then
        echo "Modified libmodbus did not change $binary" >&2
        exit 1
    fi
done
# washctl does not link libmodbus and must remain byte-identical.
cmp "$ROOT/bin/washctl" "$WORK/modified/washctl"
for binary in wash-panel washd washctl modbus-diag; do
    arm-openwrt-linux-muslgnueabi-readelf -h -A -l "$WORK/modified/$binary" > "$WORK/$binary.elf"
    grep -q 'Class:.*ELF32' "$WORK/$binary.elf"
    grep -q 'Machine:.*ARM' "$WORK/$binary.elf"
    grep -q 'Tag_CPU_arch: v7' "$WORK/$binary.elf"
    grep -q 'Tag_ABI_VFP_args: VFP registers' "$WORK/$binary.elf"
    if grep -q 'INTERP' "$WORK/$binary.elf"; then
        echo "Unexpected dynamic loader in $binary" >&2
        exit 1
    fi
done
echo 'Verified: included libmodbus source can be modified, rebuilt and relinked into all three users.'
echo 'Verified: washctl is unchanged; all outputs remain static ARMv7 hard-float programs.'

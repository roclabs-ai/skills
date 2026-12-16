#!/bin/sh
# Local checks and ARMv7 builds. No remote runner, deployment or upload.
set -eu
# Imports deliberately reject group/world-writable files. Keep fixture modes
# consistent even when a container launcher inherited a permissive umask.
umask 022
. "$(dirname "$0")/project-root.sh"
ROOT=$MCU_PROJECT
cd "$ROOT"
TOOLS=.agents/skills/mcu-tools/scripts
TESTS=.agents/skills/mcu-tools/tests
mkdir -p build/local-checks
export SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy SDL_RENDER_DRIVER=software
export HOST_CC="${HOST_CC:-clang}"
case "${1:-}" in
    prepare-host|host|static)
        export PKG_CONFIG_PATH="$ROOT/build/deps/host/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
        ;;
esac

case "${1:-}" in
    host|address|thread)
        if [ "$(id -u)" -eq 0 ]; then
            echo 'Run host tests as an ordinary user; root bypasses readonly-file checks.' >&2
            exit 1
        fi
        ;;
esac

logged() {
    check_log=$1
    shift
    printf 'Running: %s\n' "$*"
    if "$@" > "$check_log" 2>&1; then
        tail -n 8 "$check_log"
    else
        cat "$check_log"
        return 1
    fi
}

prepare_modbus_sources() {
    logged build/local-checks/fetch-libmodbus.log env LIBMODBUS_VERSION=3.1.12 \
        BUILD_DIR="$ROOT/build/libmodbus-3.1.12" \
        sh "$TOOLS/prepare-libmodbus-sources.sh"
}

build_host_modbus() {
    check_modbus_source="$ROOT/build/libmodbus-3.1.12/src/libmodbus-3.1.12"
    mkdir -p build/libmodbus-3.1.12/build-host
    (
        cd build/libmodbus-3.1.12/build-host
        "$check_modbus_source/configure" --prefix="$ROOT/build/deps/host" \
            --enable-static --disable-shared --disable-tests CC="$HOST_CC"
        make -j2
        make install
    )
}

build_arm_modbus() {
    # Same source version and configure options as build-libmodbus.sh, running
    # inside the already selected Tina container rather than nesting Docker.
    check_modbus_source="$ROOT/build/libmodbus-3.1.12/src/libmodbus-3.1.12"
    check_modbus_prefix="$ROOT/.deps/t113/libmodbus"
    mkdir -p build/libmodbus-3.1.12/build-arm
    (
        cd build/libmodbus-3.1.12/build-arm
        "$check_modbus_source/configure" --host=arm-openwrt-linux-muslgnueabi \
            --prefix="$check_modbus_prefix" --enable-static --disable-shared \
            --disable-tests CFLAGS='-Os -pipe -fPIC' LDFLAGS='-static'
        make -j2
        make install
    )
}

case "${1:-}" in
    prepare-host)
        logged build/local-checks/fetch-lvgl.log make fetch-lvgl
        prepare_modbus_sources
        logged build/local-checks/libmodbus-host.log build_host_modbus
        logged build/local-checks/wss-deps.log sh "$TOOLS/build-wss-deps.sh"
        ;;
    prepare-arm)
        logged build/local-checks/fetch-lvgl.log make fetch-lvgl
        # Prepare sources and record their identity before starting the device build.
        logged build/local-checks/wss-sources.log sh "$TOOLS/prepare-wss-sources.sh"
        prepare_modbus_sources
        logged build/local-checks/release-sources.log python3 "$TOOLS/release_materials.py" record
        ;;
    host)
        if ! pkg-config --exact-version=3.1.12 libmodbus; then
            echo 'Host integration tests require libmodbus 3.1.12; run local-checks.sh prepare-host.' >&2
            exit 1
        fi
        logged build/local-checks/libmodbus-version.log pkg-config --modversion libmodbus
        logged build/local-checks/generated-profile.log make check-generated check-profile
        logged build/local-checks/test-host.log make -k -j1 SANITIZE= test-host
        ;;
    address|thread)
        export ASAN_OPTIONS=detect_leaks=1:halt_on_error=1
        export UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1
        export TSAN_OPTIONS=halt_on_error=1
        logged "build/local-checks/$1-runtime.log" python3 "$TESTS/test_sanitizer_runtime.py" "$1"
        logged "build/local-checks/$1-unit.log" make -k -j1 "SANITIZE=$1" test-unit
        ;;
    static)
        logged build/local-checks/warnings.log make check-warnings
        logged build/local-checks/static.log make check-static
        logged build/local-checks/check-tools.log python3 "$TESTS/test_check_tools.py"
        ;;
    arm)
        # Use the launcher selection for every tool, including the ELF checks.
        CROSS_COMPILE=${CROSS_COMPILE:-arm-openwrt-linux-muslgnueabi-}
        export CROSS_COMPILE
        export CC="${CROSS_COMPILE}gcc" AR="${CROSS_COMPILE}ar" RANLIB="${CROSS_COMPILE}ranlib"
        logged build/local-checks/toolchain.log "$CC" -dumpmachine
        grep -qx arm-openwrt-linux-muslgnueabi build/local-checks/toolchain.log
        prepare_modbus_sources
        logged build/local-checks/libmodbus-arm.log build_arm_modbus
        logged build/local-checks/wss-arm.log sh "$TOOLS/build-wss-deps-arm.sh"
        logged build/local-checks/arm-build.log make -j2 all washd washctl modbus-diag
        for check_binary in wash-panel washd washctl modbus-diag; do
            file "build/$check_binary" | tee "build/local-checks/$check_binary.file.txt"
            "${CROSS_COMPILE}readelf" -h -A -l "build/$check_binary" > "build/local-checks/$check_binary.elf.txt"
            grep -q 'Class:.*ELF32' "build/local-checks/$check_binary.elf.txt"
            grep -q 'Machine:.*ARM' "build/local-checks/$check_binary.elf.txt"
            grep -q 'Tag_CPU_arch: v7' "build/local-checks/$check_binary.elf.txt"
            grep -q 'Tag_ABI_VFP_args: VFP registers' "build/local-checks/$check_binary.elf.txt"
            if grep -q 'INTERP' "build/local-checks/$check_binary.elf.txt"; then
                echo "Unexpected dynamic loader in build/$check_binary" >&2
                exit 1
            fi
        done
        logged build/local-checks/release-inputs.log make release-link-inputs
        {
            printf 'image %s\nplatform %s\n' "${WASH_TINA_IMAGE:?Use run-tina-container.sh}" "${WASH_TINA_PLATFORM:?Use run-tina-container.sh}"
            printf 'target %s\n' "$("$CC" -dumpmachine)"
            printf 'compiler_version %s\n' "$("$CC" -dumpversion)"
            for check_library in libc.a libgcc.a; do
                check_digest=$(sha256sum "$("$CC" "-print-file-name=$check_library")" | awk '{print $1}')
                printf '%s %s\n' "$check_library" "$check_digest"
            done
        } > build/release-inputs/toolchain.txt
        ;;
    *)
        echo "Usage: $0 prepare-host|prepare-arm|host|address|thread|static|arm" >&2
        exit 2
        ;;
esac

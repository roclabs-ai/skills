#!/bin/sh
# Cross-build pinned mbedtls and libwebsockets for the Tina ARMv7 musl toolchain.
# Run inside the device toolchain container, or via docker-build-device.sh.
# Keep Python helpers from changing the verified upstream source tree.
set -eu
export PYTHONDONTWRITEBYTECODE=1
. "$(dirname "$0")/project-root.sh"
ROOT=$MCU_PROJECT
cd "$ROOT"
sh "$ROOT/.agents/skills/mcu-tools/scripts/prepare-wss-sources.sh"
CC=$(command -v "${CC:-arm-openwrt-linux-muslgnueabi-gcc}")
AR=$(command -v "${AR:-arm-openwrt-linux-muslgnueabi-ar}")
RANLIB=$(command -v "${RANLIB:-arm-openwrt-linux-muslgnueabi-ranlib}")
PREFIX="$ROOT/build/deps/arm"
cmake -S third_party/src/mbedtls-3.6.7 -B build/deps/mbedtls-arm \
  -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=arm \
  -DCMAKE_C_COMPILER="$CC" -DCMAKE_AR="$AR" -DCMAKE_RANLIB="$RANLIB" \
  -DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY \
  -DENABLE_PROGRAMS=OFF -DENABLE_TESTING=OFF \
  -DUSE_SHARED_MBEDTLS_LIBRARY=OFF -DUSE_STATIC_MBEDTLS_LIBRARY=ON \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" \
  -DCMAKE_C_FLAGS="-Os"
cmake --build build/deps/mbedtls-arm -j4
cmake --install build/deps/mbedtls-arm
cmake -S third_party/src/libwebsockets-4.3.3 -B build/deps/lws-arm \
  -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=arm \
  -DCMAKE_C_COMPILER="$CC" -DCMAKE_AR="$AR" -DCMAKE_RANLIB="$RANLIB" \
  -DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY \
  -DLWS_HAVE_LIBCAP=OFF \
  -DLWS_WITH_SSL=ON -DLWS_WITH_MBEDTLS=ON \
  -DLWS_WITH_SHARED=OFF -DLWS_WITH_STATIC=ON \
  -DLWS_WITHOUT_TESTAPPS=ON -DLWS_WITHOUT_EXTENSIONS=ON \
  -DLWS_WITH_HTTP2=OFF -DLWS_WITH_MINIMAL_EXAMPLES=OFF \
  -DLWS_MBEDTLS_INCLUDE_DIRS="$PREFIX/include" \
  -DLWS_MBEDTLS_LIBRARIES="$PREFIX/lib/libmbedtls.a;$PREFIX/lib/libmbedx509.a;$PREFIX/lib/libmbedcrypto.a" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" \
  -DCMAKE_C_FLAGS="-Os"
cmake --build build/deps/lws-arm -j4
cmake --install build/deps/lws-arm
echo "WSS ARM libraries installed in $PREFIX"

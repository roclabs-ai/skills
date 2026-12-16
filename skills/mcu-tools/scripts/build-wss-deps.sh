#!/bin/sh
# Build pinned mbedtls 3.6.7 and libwebsockets 4.3.3 as static host libraries.
# Checksums are in third_party/download/SHA256SUMS. Does not enable plaintext.
# Keep Python helpers from changing the verified upstream source tree.
set -eu
export PYTHONDONTWRITEBYTECODE=1
. "$(dirname "$0")/project-root.sh"
ROOT=$MCU_PROJECT
cd "$ROOT"
PREFIX="$ROOT/build/deps/host"
sh "$ROOT/.agents/skills/mcu-tools/scripts/prepare-wss-sources.sh"
cmake -S third_party/src/mbedtls-3.6.7 -B build/deps/mbedtls-host \
  -DENABLE_PROGRAMS=OFF -DENABLE_TESTING=OFF \
  -DUSE_SHARED_MBEDTLS_LIBRARY=OFF -DUSE_STATIC_MBEDTLS_LIBRARY=ON \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" \
  -DCMAKE_C_FLAGS="-Os"
cmake --build build/deps/mbedtls-host -j4
cmake --install build/deps/mbedtls-host
# Recheck cached feature probes with the actual static libraries.
cmake -U 'LWS_HAVE_mbedtls_*' -S third_party/src/libwebsockets-4.3.3 -B build/deps/lws-host \
  -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
  -DLWS_WITH_SSL=ON -DLWS_WITH_MBEDTLS=ON \
  -DLWS_WITH_SHARED=OFF -DLWS_WITH_STATIC=ON \
  -DLWS_WITHOUT_TESTAPPS=ON -DLWS_WITHOUT_EXTENSIONS=ON \
  -DLWS_WITH_HTTP2=OFF -DLWS_WITH_MINIMAL_EXAMPLES=OFF \
  -DLWS_MBEDTLS_INCLUDE_DIRS="$PREFIX/include" \
  -DMBEDTLS_LIBRARY="$PREFIX/lib/libmbedtls.a" \
  -DMBEDX509_LIBRARY="$PREFIX/lib/libmbedx509.a" \
  -DMBEDCRYPTO_LIBRARY="$PREFIX/lib/libmbedcrypto.a" \
  -DLWS_MBEDTLS_LIBRARIES="$PREFIX/lib/libmbedtls.a;$PREFIX/lib/libmbedx509.a;$PREFIX/lib/libmbedcrypto.a" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" \
  -DCMAKE_C_FLAGS="-Os"
cmake --build build/deps/lws-host -j4
cmake --install build/deps/lws-host
echo "WSS host libraries installed in $PREFIX"

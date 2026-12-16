#!/bin/sh
# Verify, unpack and patch pinned WSS dependencies for host or ARM builds.
set -eu
. "$(dirname "$0")/project-root.sh"
ROOT=$MCU_PROJECT
cd "$ROOT"

verify_archive() {
  package=$1
  version=$2
  archive=$3
  if [ ! -f "$archive" ]; then
    echo "Missing pinned source archive: $archive" >&2
    exit 1
  fi
  expected=$(awk -v package="$package" -v version="$version" \
    '$1 == package && $2 == version { print $3 }' third_party/download/SHA256SUMS)
  if [ -z "$expected" ]; then
    echo "Missing checksum for $package $version" >&2
    exit 1
  fi
  if command -v sha256sum >/dev/null 2>&1; then
    actual=$(sha256sum "$archive" | awk '{ print $1 }')
  else
    actual=$(shasum -a 256 "$archive" | awk '{ print $1 }')
  fi
  if [ "$actual" != "$expected" ]; then
    echo "Checksum mismatch for $archive" >&2
    exit 1
  fi
}

mbed=third_party/download/mbedtls-3.6.7.tar.bz2
lws=third_party/download/libwebsockets-4.3.3.tar.gz
verify_archive mbedtls 3.6.7 "$mbed"
verify_archive libwebsockets 4.3.3 "$lws"
mkdir -p third_party/src build/deps
if [ ! -d third_party/src/mbedtls-3.6.7 ]; then
  tar -xjf "$mbed" -C third_party/src
fi
if [ ! -d third_party/src/libwebsockets-4.3.3 ]; then
  tar -xzf "$lws" -C third_party/src
fi

source_file=third_party/src/libwebsockets-4.3.3/lib/tls/mbedtls/mbedtls-extensions.c
if ! grep -Fq '/* mbedtls 3.6 keeps this parser, but only in the private header. */' "$source_file"; then
  patch -p1 -d third_party/src/libwebsockets-4.3.3 \
    < third_party/patches/libwebsockets-4.3.3-mbedtls-3.6.patch
fi

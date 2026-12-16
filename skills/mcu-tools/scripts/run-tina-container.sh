#!/bin/sh
# One immutable toolchain selection for local builds and release relinking.
set -eu
. "$(dirname "$0")/project-root.sh"
ROOT_DIR=$MCU_PROJECT
LOCK="$ROOT_DIR/config/tina-toolchain.lock"
DEFAULT_IMAGE=$(awk '$1 == "image" && NF == 2 { print $2 }' "$LOCK")
DEFAULT_PLATFORM=$(awk '$1 == "platform" && NF == 2 { print $2 }' "$LOCK")
IMAGE=${TINA_DOCKER_IMAGE:-$DEFAULT_IMAGE}
PLATFORM=${TINA_DOCKER_PLATFORM:-$DEFAULT_PLATFORM}

if ! printf '%s\n' "$IMAGE" | LC_ALL=C grep -Eq '^([a-zA-Z0-9][a-zA-Z0-9._:/-]*@)?sha256:[0-9a-f]{64}$' ||
   [ "$(printf '%s\n' "$IMAGE" | wc -l | tr -d ' ')" != 1 ]; then
    echo 'Tina image must be a full repository@sha256 digest or local sha256 image ID; tags are not accepted.' >&2
    exit 1
fi
case "$PLATFORM" in
    linux/amd64|linux/arm64) ;;
    *) echo "Unsupported Tina platform: $PLATFORM" >&2; exit 1 ;;
esac
if [ "$IMAGE" != "$DEFAULT_IMAGE" ] && [ -z "${TINA_DOCKER_PLATFORM:-}" ]; then
    echo 'Set TINA_DOCKER_PLATFORM explicitly when selecting another pinned image.' >&2
    exit 1
fi
if [ "$(uname -m)" = arm64 ] && [ "$PLATFORM" = linux/amd64 ]; then
    source=config/tina-toolchain.lock
    if [ -n "${TINA_DOCKER_PLATFORM:-}" ]; then source=TINA_DOCKER_PLATFORM; fi
    echo "Warning: $source selected linux/amd64 on ARM64. The pinned build will use emulation." >&2
fi
if [ "${1:-}" = --print ]; then
    printf 'image=%s\nplatform=%s\n' "$IMAGE" "$PLATFORM"
    exit 0
fi
if [ "$#" -eq 0 ]; then
    echo "Usage: $0 [--print] command [arguments...]" >&2
    exit 2
fi
command -v docker >/dev/null 2>&1 || { echo 'docker is required' >&2; exit 1; }
if ! actual_platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$IMAGE" 2>/dev/null); then
    case "$IMAGE" in
        sha256:*)
            echo "Pinned local image is not installed: $IMAGE" >&2
            echo 'Load the verified ARM64 OCI archive first; see docs/local-checks.md.' >&2
            exit 1
            ;;
    esac
    docker pull --platform "$PLATFORM" "$IMAGE"
    actual_platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$IMAGE")
fi
if [ "$actual_platform" != "$PLATFORM" ]; then
    echo "Tina image architecture mismatch: requested $PLATFORM, found $actual_platform" >&2
    exit 1
fi
printf 'image=%s platform=%s\n' "$IMAGE" "$PLATFORM"
exec docker run --rm --network none --platform "$PLATFORM" \
    --mount "type=bind,src=$ROOT_DIR,dst=/work" --workdir /work \
    --env "WASH_TINA_IMAGE=$IMAGE" --env "WASH_TINA_PLATFORM=$PLATFORM" \
    "$IMAGE" sh -c '
set -eu
case "$(uname -m):$WASH_TINA_PLATFORM" in
    x86_64:linux/amd64) tina_host=linux-x86 ;;
    aarch64:linux/arm64) tina_host=linux-arm64 ;;
    *) echo "Tina container architecture does not match its image metadata" >&2; exit 1 ;;
esac
toolchain=${T113_TOOLCHAIN:-${TINA_TOOLCHAIN:-${TINA_TOOLCHAIN_PREFIX:-}}}
if [ -n "${T113_TOOLCHAIN_BIN:-}" ]; then
    PATH="$T113_TOOLCHAIN_BIN:$PATH"
elif [ -n "$toolchain" ]; then
    PATH="$toolchain/bin:$PATH"
elif ! command -v arm-openwrt-linux-muslgnueabi-gcc >/dev/null 2>&1; then
    for bin in /home/*/t113/Tina-Linux/prebuilt/gcc/"$tina_host"/arm/toolchain-sunxi-musl/toolchain/bin; do
        if [ -x "$bin/arm-openwrt-linux-muslgnueabi-gcc" ]; then PATH="$bin:$PATH"; break; fi
    done
fi
CROSS_COMPILE=${CROSS_COMPILE:-arm-openwrt-linux-muslgnueabi-}
export PATH CROSS_COMPILE
[ "$("${CROSS_COMPILE}gcc" -dumpmachine)" = arm-openwrt-linux-muslgnueabi ] || exit 1
exec "$@"
' sh "$@"

#!/usr/bin/env sh
# Cross-build device targets inside the TinaLinux ARMv7 musl toolchain container.

set -eu

. "$(dirname "$0")/project-root.sh"
if [ "$#" -eq 0 ]; then
  set -- all modbus-diag
fi
sh "$SCRIPT_DIR/run-tina-container.sh" env "WASH_BUILD_CLEAN=${DOCKER_BUILD_CLEAN:-0}" sh -c '
set -eu
if [ "$WASH_BUILD_CLEAN" = 1 ]; then make clean; fi
make "$@" CC="${CROSS_COMPILE}gcc" CROSS_COMPILE="$CROSS_COMPILE"
file build/wash-panel || true
file build/modbus-diag || true
' sh "$@"

echo "device build complete"

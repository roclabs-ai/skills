#!/bin/sh
set -eu

. "$(dirname "$0")/project-root.sh"
PROJECT_ROOT=$MCU_PROJECT
SIMULATOR_LANGUAGE=${SIMULATOR_LANGUAGE:-zh}
SIMULATOR_SCREEN=${SIMULATOR_SCREEN:-}
SIMULATOR_MODBUS_CONFIG=${SIMULATOR_MODBUS_CONFIG:-$PROJECT_ROOT/config/modbus-runtime.conf}
SIMULATOR_SERIAL=${SIMULATOR_SERIAL:-/tmp/modbus-studio-vcom-a}

usage() {
  cat <<'EOF'
Usage: ./.agents/skills/mcu-tools/scripts/run-simulator.sh [simulator options]

Build and run the macOS SDL2 simulator.

Examples:
  ./.agents/skills/mcu-tools/scripts/run-simulator.sh
  ./.agents/skills/mcu-tools/scripts/run-simulator.sh --language en --screen catalog
  ./.agents/skills/mcu-tools/scripts/run-simulator.sh --serial /tmp/another-vcom
  SIMULATOR_SCREEN=alarms ./.agents/skills/mcu-tools/scripts/run-simulator.sh

Environment:
  SIMULATOR_LANGUAGE  Default language: zh, en, or es (default: zh)
  SIMULATOR_SCREEN    Optional initial screen name, UUID, or numeric ID
  SIMULATOR_MODBUS_CONFIG  Modbus config file (default: project runtime config)
  SIMULATOR_SERIAL    Local virtual serial device

Modbus:
  Loads the project runtime config, then uses /tmp/modbus-studio-vcom-a in
  RS-232 mode for the local PTY. Command-line options override these defaults.
EOF
}

case ${1:-} in
  -h|--help)
    usage
    exit 0
    ;;
esac

if ! command -v make >/dev/null 2>&1; then
  echo "Missing build tool: make" >&2
  exit 1
fi
if ! command -v pkg-config >/dev/null 2>&1; then
  echo "Missing dependency: pkg-config" >&2
  echo "Install it with: brew install pkg-config" >&2
  exit 1
fi
if ! pkg-config --exists sdl2; then
  echo "Missing dependency: SDL2" >&2
  echo "Install it with: brew install sdl2" >&2
  exit 1
fi
if ! pkg-config --exists libmodbus; then
  echo "Missing dependency: libmodbus" >&2
  echo "Install it with: brew install libmodbus" >&2
  exit 1
fi

case "$SIMULATOR_MODBUS_CONFIG" in
  /*) ;;
  *) echo "SIMULATOR_MODBUS_CONFIG must be an absolute path" >&2; exit 2 ;;
esac
if [ ! -f "$SIMULATOR_MODBUS_CONFIG" ]; then
  echo "Missing simulator Modbus config: $SIMULATOR_MODBUS_CONFIG" >&2
  exit 2
fi

cd "$PROJECT_ROOT"
make simulator
mkdir -p "$PROJECT_ROOT/build/simulator-state"
export WASH_OPERATION_LOG_FILE=${WASH_OPERATION_LOG_FILE-$PROJECT_ROOT/build/simulator-state/operations.jsonl}

# Seed the source 340 machine selection on first use; retain subsequent settings.
if [ "${WASH_DATABASE_FILE+x}" != x ] && [ "${WASH_LOCAL_STATE_FILE+x}" != x ]; then
  mkdir -p "$PROJECT_ROOT/build/simulator-state"
  export WASH_DATABASE_FILE="$PROJECT_ROOT/build/simulator-state/wash.db"
  export WASH_LOCAL_STATE_FILE="$PROJECT_ROOT/config/simulator-340-state.csv"
fi

if [ -n "$SIMULATOR_SCREEN" ]; then
  exec ./build/wash-panel-simulator \
    --modbus-config "$SIMULATOR_MODBUS_CONFIG" \
    --serial "$SIMULATOR_SERIAL" \
    --rs232 \
    --language "$SIMULATOR_LANGUAGE" \
    --screen "$SIMULATOR_SCREEN" \
    "$@"
fi

exec ./build/wash-panel-simulator \
  --modbus-config "$SIMULATOR_MODBUS_CONFIG" \
  --serial "$SIMULATOR_SERIAL" \
  --rs232 \
  --language "$SIMULATOR_LANGUAGE" \
  --screen home \
  "$@"

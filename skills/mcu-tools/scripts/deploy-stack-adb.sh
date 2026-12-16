#!/bin/sh
set -eu

. "$(dirname "$0")/project-root.sh"
ROOT_DIR=$MCU_PROJECT

: "${ADB_SERIAL:?Set ADB_SERIAL to the verified target device}"
REMOTE_DIR=${REMOTE_DIR:-/tmp/wash-panel}
WASH_ARTIFACT=${WASH_ARTIFACT:-"$ROOT_DIR/build/wash-panel"}

case $REMOTE_DIR in
  /*) ;;
  *) echo "REMOTE_DIR must be an absolute path: $REMOTE_DIR" >&2; exit 1 ;;
esac
case $REMOTE_DIR in
  *"'"*) echo "REMOTE_DIR must not contain a single quote" >&2; exit 1 ;;
esac
for artifact in "$WASH_ARTIFACT"; do
  if [ ! -f "$artifact" ]; then
    echo "Artifact not found: $artifact" >&2
    exit 1
  fi
done
for asset in "$SCRIPT_DIR/run-device.sh" "$SCRIPT_DIR/run-stack.sh"; do
  if [ ! -f "$asset" ]; then
    echo "Deployment asset not found: $asset" >&2
    exit 1
  fi
done

adb_cmd() {
  if [ -n "$ADB_SERIAL" ]; then adb -s "$ADB_SERIAL" "$@"; else adb "$@"; fi
}

install_file() {
  source_path=$1
  target_path=$2
  mode=$3
  base=$(basename "$target_path")
  staging="$REMOTE_DIR/.$base.new"
  adb_cmd push "$source_path" "$staging"
  adb_cmd shell "chmod '$mode' '$staging' && mv -f '$staging' '$target_path'"
}

if [ "$(adb_cmd get-state 2>/dev/null || true)" != "device" ]; then
  echo "ADB device is not online: ${ADB_SERIAL:-default}" >&2
  exit 1
fi

adb_cmd shell "mkdir -p '$REMOTE_DIR'"
install_file "$WASH_ARTIFACT" "$REMOTE_DIR/wash-panel" 700
install_file "$SCRIPT_DIR/run-device.sh" "$REMOTE_DIR/run-device.sh" 700
install_file "$SCRIPT_DIR/run-stack.sh" "$REMOTE_DIR/run-stack.sh" 700

echo "Installed wash-panel in $REMOTE_DIR"
echo "After provisioning passwords.thp, run: $REMOTE_DIR/run-stack.sh"

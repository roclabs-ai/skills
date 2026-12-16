#!/bin/sh
set -eu

. "$(dirname "$0")/project-root.sh"
ROOT_DIR=$MCU_PROJECT

ARTIFACT=${1:-"$ROOT_DIR/build/wash-panel"}
: "${ADB_SERIAL:?Set ADB_SERIAL to the verified target device}"
REMOTE_DIR=${REMOTE_DIR:-/tmp/wash-panel}

if [ ! -f "$ARTIFACT" ]; then
  echo "Artifact not found: $ARTIFACT" >&2
  exit 1
fi
case $REMOTE_DIR in
  /*) ;;
  *)
    echo "REMOTE_DIR must be an absolute path: $REMOTE_DIR" >&2
    exit 1
    ;;
esac
case $REMOTE_DIR in
  *"'"*)
    echo "REMOTE_DIR must not contain a single quote" >&2
    exit 1
    ;;
esac

adb_cmd() {
  if [ -n "$ADB_SERIAL" ]; then
    adb -s "$ADB_SERIAL" "$@"
  else
    adb "$@"
  fi
}

base=$(basename "$ARTIFACT")
case $base in
  *"'"*) echo "Artifact basename must not contain a single quote" >&2; exit 1 ;;
esac
staging="$REMOTE_DIR/.$base.new"

if [ "$(adb_cmd get-state 2>/dev/null || true)" != "device" ]; then
  echo "ADB device is not online: ${ADB_SERIAL:-default}" >&2
  exit 1
fi

adb_cmd shell "mkdir -p '$REMOTE_DIR'"
adb_cmd push "$ARTIFACT" "$staging"
adb_cmd shell "chmod 700 '$staging' && mv -f '$staging' '$REMOTE_DIR/$base'"
adb_cmd shell "'$REMOTE_DIR/$base'"

#!/bin/sh
set -eu

APP=${WASH_APP:-/tmp/wash-panel/wash-panel}
STATE_DIR=${WASH_STATE_DIR:-/opt/wash-panel/state}
PASSWORD_FILE=${WASH_PASSWORD_HASH_FILE:-/etc/wash-panel/passwords.thp}
MODBUS_CONFIG=${WASH_MODBUS_CONFIG:-/etc/wash-panel/modbus.conf}

case $APP in
  /*) ;;
  *) echo "WASH_APP must be an absolute path" >&2; exit 2 ;;
esac
case $STATE_DIR in
  /*) ;;
  *) echo "WASH_STATE_DIR must be an absolute path" >&2; exit 2 ;;
esac
case $PASSWORD_FILE in
  /*) ;;
  *) echo "WASH_PASSWORD_HASH_FILE must be an absolute path" >&2; exit 2 ;;
esac
case $MODBUS_CONFIG in
  /*) ;;
  *) echo "WASH_MODBUS_CONFIG must be an absolute path" >&2; exit 2 ;;
esac

if [ ! -x "$APP" ]; then
  echo "HMI binary is not executable: $APP" >&2
  exit 1
fi
if [ -L "$STATE_DIR" ]; then
  echo "Refusing symlinked state directory: $STATE_DIR" >&2
  exit 1
fi
if [ -L "$PASSWORD_FILE" ]; then
  echo "Refusing symlinked THP1 password file: $PASSWORD_FILE" >&2
  exit 1
fi
if [ ! -f "$PASSWORD_FILE" ]; then
  echo "Provisioned THP1 password file is missing: $PASSWORD_FILE" >&2
  exit 1
fi
if [ -L "$MODBUS_CONFIG" ] || [ ! -f "$MODBUS_CONFIG" ]; then
  echo "Modbus runtime config is missing or symlinked: $MODBUS_CONFIG" >&2
  exit 1
fi

mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
chmod 600 "$PASSWORD_FILE"

export WASH_PASSWORD_HASH_FILE=$PASSWORD_FILE
export WASH_DATABASE_FILE=${WASH_DATABASE_FILE:-$STATE_DIR/wash.db}
export WASH_OPERATION_LOG_FILE=${WASH_OPERATION_LOG_FILE-$STATE_DIR/operations.jsonl}
# Legacy files are import sources only; SQLite owns all subsequent saves.
export WASH_LOCAL_STATE_FILE=$STATE_DIR/local-state.csv
export WASH_ALARM_HISTORY_FILE=$STATE_DIR/alarm-history.csv
export WASH_MODBUS_CONFIG=$MODBUS_CONFIG

exec "$APP" "$@"

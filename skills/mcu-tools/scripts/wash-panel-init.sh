#!/bin/sh /etc/rc.common

START=99
STOP=10

APP_DIR=/opt/wash-panel
STATE_DIR=/opt/wash-panel/state
CONFIG_DIR=/etc/wash-panel
PIDFILE=/tmp/wash-panel-stack.pid
LOGFILE=/tmp/wash-panel-stack.log
STACK=$APP_DIR/run-stack.sh

WASH_INPUT=${WASH_INPUT:-/dev/input/event2}

is_running() {
    [ -f "$PIDFILE" ] || return 1
    pid=$(cat "$PIDFILE" 2>/dev/null) || return 1
    kill -0 "$pid" 2>/dev/null
}

start_stack() {
    if is_running; then
        echo "wash-panel stack already running"
        return 0
    fi
    if [ ! -x "$STACK" ]; then
        echo "Missing persistent HMI stack: $STACK" >&2
        return 1
    fi
    if [ ! -f "$CONFIG_DIR/passwords.thp" ]; then
        echo "Missing provisioned password file: $CONFIG_DIR/passwords.thp" >&2
        return 1
    fi
    if [ ! -f "$CONFIG_DIR/modbus.conf" ]; then
        echo "Missing Modbus runtime config: $CONFIG_DIR/modbus.conf" >&2
        return 1
    fi
    mkdir -p "$STATE_DIR"
    chmod 700 "$STATE_DIR"
    chmod 600 "$CONFIG_DIR/passwords.thp" "$CONFIG_DIR/modbus.conf"
    export WASH_APP=$APP_DIR/wash-panel
    export WASH_STATE_DIR=$STATE_DIR
    export WASH_PASSWORD_HASH_FILE=$CONFIG_DIR/passwords.thp
    export WASH_MODBUS_CONFIG=$CONFIG_DIR/modbus.conf
    export TUNNEL_STACK_LOG=$LOGFILE
    echo "Starting wash-panel stack"
    : >"$LOGFILE"
    chmod 600 "$LOGFILE"
    rm -f "$PIDFILE"
    if command -v start-stop-daemon >/dev/null 2>&1; then
        start-stop-daemon -S -b -m -p "$PIDFILE" -x "$STACK" -- \
            --input "$WASH_INPUT" || return 1
    else
        trap '' HUP
        "$STACK" --input "$WASH_INPUT" </dev/null &
        echo $! >"$PIDFILE"
    fi
    chmod 600 "$PIDFILE"
}

stop_stack() {
    if ! is_running; then
        rm -f "$PIDFILE"
        return 0
    fi
    pid=$(cat "$PIDFILE")
    kill "$pid" 2>/dev/null || true
    count=0
    # The inner supervisor owns the HMI's bounded recovery and cleanup (80s).
    while kill -0 "$pid" 2>/dev/null && [ "$count" -lt 90 ]; do
        sleep 1
        count=$((count + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then
        kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$PIDFILE"
}

start() {
    start_stack
}

stop() {
    stop_stack
}

restart() {
    stop_stack
    start_stack
}

status() {
    if is_running; then
        echo "wash-panel stack is running"
    else
        echo "wash-panel stack is stopped"
        return 1
    fi
}

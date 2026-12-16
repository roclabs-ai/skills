#!/bin/sh
set -eu

if [ -n "${TUNNEL_STACK_LOG:-}" ]; then
  exec >>"$TUNNEL_STACK_LOG" 2>&1
fi

SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" && pwd)
WASH_PID=
WASH_STATUS=1

stop_stack() {
  # One cleanup owns the child; a repeated signal or EXIT cannot kill it twice.
  trap '' INT TERM
  trap - EXIT
  if [ -z "$WASH_PID" ]; then return; fi
  kill "$WASH_PID" 2>/dev/null || true

  # The evdev/framebuffer process can briefly remain in uninterruptible I/O.
  # Wi-Fi recovery has a 60-second budget plus an in-flight command (5s).
  # Leave room for release, serial, storage and log shutdown (2s each).
  count=0
  while [ "$count" -lt 80 ]; do
    if ! kill -0 "$WASH_PID" 2>/dev/null; then break; fi
    sleep 1
    count=$((count + 1))
  done
  if kill -0 "$WASH_PID" 2>/dev/null; then
    kill -9 "$WASH_PID" 2>/dev/null || true
    # Even SIGKILL cannot promptly reap uninterruptible I/O. Do not wait here.
    WASH_STATUS=1
  else
    # The child has exited, so wait only collects its preserved status. A lost
    # status (wait returns 127) must not become a successful shutdown either.
    WASH_STATUS=0
    wait "$WASH_PID" 2>/dev/null || WASH_STATUS=$?
  fi
  WASH_PID=
}

trap 'stop_stack; exit "$WASH_STATUS"' INT TERM
trap stop_stack EXIT

"$SCRIPT_DIR/run-device.sh" "$@" &
WASH_PID=$!

while kill -0 "$WASH_PID" 2>/dev/null; do
  sleep 1
done

# No child remains to stop; preserve the status across signal/exit cleanup.
trap '' INT TERM
WASH_STATUS=0
wait "$WASH_PID" 2>/dev/null || WASH_STATUS=$?
WASH_PID=
echo "wash-panel stopped" >&2
exit "$WASH_STATUS"

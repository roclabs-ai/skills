#!/bin/sh
set -eu

. "$(dirname "$0")/project-root.sh"
ROOT_DIR=$MCU_PROJECT

: "${ADB_SERIAL:?Set ADB_SERIAL to the verified target device}"
PASSWORD_FILE=${PASSWORD_FILE:-}
# Generated passwords are kept here, outside the repository, owner-only.
PASSWORD_RECORD=${PASSWORD_RECORD:-$HOME/.wash-panel/device-passwords.csv}
APP_DIR=${APP_DIR:-/opt/wash-panel}
STATE_DIR=${STATE_DIR:-$APP_DIR/state}
CONFIG_DIR=${CONFIG_DIR:-/etc/wash-panel}
REMOTE_PASSWORD=$CONFIG_DIR/passwords.thp
REMOTE_MODBUS_CONFIG=$CONFIG_DIR/modbus.conf
# Names below were created on devices by earlier tunnel-hmi installs; keep
# them so upgrades still find the old layout and the pristine backups.
LEGACY_STATE_DIR=/overlay/tunnel-hmi
LEGACY_PASSWORD=/etc/tunnel-hmi/passwords.thp
LEGACY_INIT_SCRIPT=/etc/init.d/tunnel-hmi
LEGACY_STACK_PID=/tmp/tunnel-hmi-stack.pid
INIT_SCRIPT=/etc/init.d/wash-panel
LOAD_CONFIG=/etc/init.d/load_script.conf
LOAD_CONFIG_BACKUP=/etc/init.d/load_script.conf.before-tunnel-hmi
LEGACY_RESTART=/opt/lft-water-screen/bin/restart.sh
LEGACY_BACKUP=/opt/lft-water-screen/bin/restart.sh.before-tunnel-hmi

if [ -n "$PASSWORD_FILE" ] && [ ! -f "$PASSWORD_FILE" ]; then
    echo "PASSWORD_FILE does not exist: $PASSWORD_FILE" >&2
    exit 1
fi

for file in "$ROOT_DIR/build/wash-panel" \
            "$ROOT_DIR/config/modbus-runtime.conf" \
            "$SCRIPT_DIR/run-device.sh" "$SCRIPT_DIR/run-stack.sh" \
            "$SCRIPT_DIR/wash-panel-init.sh" "$SCRIPT_DIR/legacy-restart-wrapper.sh"; do
    if [ ! -f "$file" ]; then
        echo "Missing deployment file: $file" >&2
        exit 1
    fi
done

adb_cmd() {
    adb -s "$ADB_SERIAL" "$@"
}

install_file() {
    source_path=$1
    target_path=$2
    mode=$3
    staging=$target_path.new
    adb_cmd push "$source_path" "$staging"
    adb_cmd shell "chmod '$mode' '$staging' && mv -f '$staging' '$target_path'"
}

if [ "$(adb_cmd get-state 2>/dev/null || true)" != "device" ]; then
    echo "ADB device is not online: $ADB_SERIAL" >&2
    exit 1
fi

adb_cmd shell "mkdir -p '$APP_DIR' '$STATE_DIR' '$CONFIG_DIR' && chmod 700 '$APP_DIR' '$STATE_DIR' '$CONFIG_DIR'"
# Settle passwords before replacing the app: device builds refuse to start
# without them, so a failure here must leave the installed app untouched.
if [ -n "$PASSWORD_FILE" ]; then
    install_file "$PASSWORD_FILE" "$REMOTE_PASSWORD" 600
else
    remote_password_state=$(adb_cmd shell "if [ -f '$REMOTE_PASSWORD' ]; then echo current; elif [ -f '$LEGACY_PASSWORD' ]; then echo legacy-config; elif [ -f '$LEGACY_STATE_DIR/passwords.thp' ]; then echo legacy; else echo missing; fi" | tr -d '\r')
    case "$remote_password_state" in
      current) ;;
      legacy-config)
        adb_cmd shell "cp '$LEGACY_PASSWORD' '$REMOTE_PASSWORD' && chmod 600 '$REMOTE_PASSWORD'"
        ;;
      legacy)
        adb_cmd shell "cp '$LEGACY_STATE_DIR/passwords.thp' '$REMOTE_PASSWORD' && chmod 600 '$REMOTE_PASSWORD'"
        ;;
      missing)
        # First install: unique random passwords per device, recorded by the
        # fused chip id before they are installed.
        chip_id=$(adb_cmd shell "awk -F': *' '/sunxi_serial/{print \$2}' /sys/class/sunxi_info/sys_info" | tr -d '\r')
        generated=$(mktemp "${TMPDIR:-/tmp}/wash-passwords.XXXXXX")
        trap 'rm -f "$generated"' EXIT
        python3 "$SCRIPT_DIR/hash_wash_passwords.py" "$generated" \
            --generate --device-id "$chip_id" --record "$PASSWORD_RECORD"
        install_file "$generated" "$REMOTE_PASSWORD" 600
        rm -f "$generated"
        ;;
      *)
        echo "Unable to read password state from the device: $remote_password_state" >&2
        exit 1
        ;;
    esac
fi
install_file "$ROOT_DIR/build/wash-panel" "$APP_DIR/wash-panel" 700
install_file "$SCRIPT_DIR/run-device.sh" "$APP_DIR/run-device.sh" 700
install_file "$SCRIPT_DIR/run-stack.sh" "$APP_DIR/run-stack.sh" 700
# Keep the serial settings already commissioned on this device during upgrades.
if ! adb_cmd shell "test -f '$REMOTE_MODBUS_CONFIG'"; then
    install_file "$ROOT_DIR/config/modbus-runtime.conf" "$REMOTE_MODBUS_CONFIG" 600
fi

# One-time state migration from the earlier direct-/overlay layout. Keep the
# old directory as a rollback copy until the new installation is verified.
for state_file in local-state.csv alarm-history.csv; do
    adb_cmd shell "if [ -f '$LEGACY_STATE_DIR/$state_file' ] && [ ! -f '$STATE_DIR/$state_file' ]; then cp '$LEGACY_STATE_DIR/$state_file' '$STATE_DIR/$state_file' && chmod 600 '$STATE_DIR/$state_file'; fi"
done
install_file "$SCRIPT_DIR/wash-panel-init.sh" "$INIT_SCRIPT" 700

# TinaLinux rcS starts the names listed in load_script.conf. Preserve unrelated
# entries, disable device_platform (which launches water), and enable this app.
adb_cmd shell "test -f '$LOAD_CONFIG_BACKUP' || cp '$LOAD_CONFIG' '$LOAD_CONFIG_BACKUP'"
adb_cmd shell "awk 'NF && \$0 != \"device_platform\" && \$0 != \"S99wash-panel\" && \$0 != \"wash-panel\" && \$0 != \"S99tunnel-hmi\" && \$0 != \"tunnel-hmi\" { print } END { print \"wash-panel\" }' '$LOAD_CONFIG' > '$LOAD_CONFIG.new' && chmod 644 '$LOAD_CONFIG.new' && mv -f '$LOAD_CONFIG.new' '$LOAD_CONFIG'"

if adb_cmd shell "test -f '$LEGACY_RESTART'"; then
    if ! adb_cmd shell "test -f '$LEGACY_BACKUP'"; then
        adb_cmd shell "cp '$LEGACY_RESTART' '$LEGACY_BACKUP' && chmod 700 '$LEGACY_BACKUP'"
    fi
    install_file "$SCRIPT_DIR/legacy-restart-wrapper.sh" "$LEGACY_RESTART" 700
fi

adb_cmd shell "/etc/init.d/device_platform stop 2>/dev/null || true"
# An install under the old name would otherwise keep running with its own
# lock file and compete for the serial port. Its files stay for rollback.
adb_cmd shell "if [ -x '$LEGACY_INIT_SCRIPT' ]; then '$LEGACY_INIT_SCRIPT' stop; count=0; while [ \"\$count\" -lt 30 ]; do pid=\$(cat '$LEGACY_STACK_PID' 2>/dev/null || true); if [ -z \"\$pid\" ] || ! kill -0 \"\$pid\" 2>/dev/null; then exit 0; fi; sleep 1; count=\$((count + 1)); done; echo 'old tunnel-hmi stack did not stop' >&2; exit 1; fi"
adb_cmd shell "killall water lft-water-screen device-platformd device-platform-agent kiosk-guard device-factory 2>/dev/null || true"
# This firmware's rc.common backgrounds every action. Keep the same adb shell
# alive until restart has replaced the old stack; otherwise the action can
# receive SIGHUP when a one-shot adb shell disconnects.
adb_cmd shell "old_pid=\$(cat /tmp/wash-panel-stack.pid 2>/dev/null || true); '$INIT_SCRIPT' restart; count=0; while [ \"\$count\" -lt 45 ]; do pid=\$(cat /tmp/wash-panel-stack.pid 2>/dev/null || true); if [ -n \"\$pid\" ] && [ \"\$pid\" != \"\$old_pid\" ] && kill -0 \"\$pid\" 2>/dev/null; then command=\$(tr '\\000' ' ' < /proc/\$pid/cmdline 2>/dev/null || true); case \"\$command\" in *'$APP_DIR/run-stack.sh'*) exit 0 ;; esac; fi; sleep 1; count=\$((count + 1)); done; echo 'wash-panel failed to restart from $APP_DIR' >&2; exit 1"
echo "Persistent wash-panel stack installed in $APP_DIR"
echo "Runtime config available at $REMOTE_MODBUS_CONFIG"
echo "Startup switched from device_platform/water to wash-panel in $LOAD_CONFIG"
if adb_cmd shell "test -f '$LEGACY_BACKUP'"; then
    echo "Factory restart hook backed up as $LEGACY_BACKUP"
fi

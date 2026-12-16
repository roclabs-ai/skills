#!/bin/sh
# TinaLinux rc.final invokes S?? scripts. Keep network retries in the background.
PID_FILE=/tmp/wash-time-sync.pid
LOG_FILE=/tmp/wash-time-sync.log

running() {
    [ -f "$PID_FILE" ] || return 1
    read -r task_pid < "$PID_FILE" || return 1
    case "$task_pid" in ''|*[!0-9]*) return 1 ;; esac
    [ -r "/proc/$task_pid/cmdline" ] || return 1
    tr '\000' ' ' < "/proc/$task_pid/cmdline" | grep -F 'S96wash-time-sync worker' >/dev/null
}

sync_once() {
    /usr/sbin/ntpd -n -q -p ntp5.aliyun.com -p 0.openwrt.pool.ntp.org &
    ntp_pid=$!
    (sleep 45; kill "$ntp_pid" 2>/dev/null) &
    watchdog_pid=$!
    wait "$ntp_pid"
    result=$?
    kill "$watchdog_pid" 2>/dev/null
    wait "$watchdog_pid" 2>/dev/null
    [ "$result" -eq 0 ] || return 1
    /sbin/hwclock -w -u || return 1
    return 0
}

case "${1:-start}" in
    start|boot)
        running && exit 0
        /bin/sh "$0" worker >>"$LOG_FILE" 2>&1 &
        ;;
    worker)
        echo "$$" > "$PID_FILE"
        while :; do
            if sync_once; then
                echo "$(date -u) clock synchronized"
                sleep 21600
            else
                echo "$(date -u) clock sync failed; retrying"
                sleep 60
            fi
        done
        ;;
    status)
        if running; then echo 'time sync: running'; else echo 'time sync: stopped'; exit 1; fi
        ;;
    *) echo 'Usage: S96wash-time-sync {start|status}' >&2; exit 2 ;;
esac

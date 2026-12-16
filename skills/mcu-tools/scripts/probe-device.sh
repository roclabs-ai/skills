#!/bin/sh
set -eu

. "$(dirname "$0")/project-root.sh"
ROOT_DIR=$MCU_PROJECT

: "${ADB_SERIAL:?Set ADB_SERIAL to the verified target device}"
OUT=${OUT:-"$ROOT_DIR/docs/device-capture.txt"}

adb_cmd() {
  if [ -n "$ADB_SERIAL" ]; then
    adb -s "$ADB_SERIAL" "$@"
  else
    adb "$@"
  fi
}

mkdir -p "$(dirname "$OUT")"

{
  echo "# Device Capture"
  echo
  echo "## adb devices"
  adb devices || true
  echo
  echo "## uname"
  adb_cmd shell 'uname -a && uname -m' || true
  echo
  echo "## release"
  adb_cmd shell 'cat /etc/openwrt_release; cat /proc/version' || true
  echo
  echo "## cpu and memory"
  adb_cmd shell 'cat /proc/cpuinfo; cat /proc/meminfo' || true
  echo
  echo "## libc and c++ runtime"
  adb_cmd shell 'ls -l /lib/ld-* /lib/libc.so* /lib/libstdc++* /lib/libgcc_s* 2>/dev/null' || true
  echo
  echo "## tools"
  # The variables below must expand in the remote BusyBox shell, not locally.
  # shellcheck disable=SC2016
  adb_cmd shell 'for x in gcc g++ cmake make bash python3 curl wget git systemctl service opkg apt yum; do command -v $x || echo missing:$x; done' || true
  echo
  echo "## filesystems"
  adb_cmd shell 'mount; df -h; cat /proc/cmdline' || true
  echo
  echo "## serial devices"
  adb_cmd shell 'ls /dev/ttyS* /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || true' || true
} > "$OUT"

echo "Wrote $OUT"

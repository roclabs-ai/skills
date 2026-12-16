#!/bin/sh
# TinaLinux rc.final executes /etc/init.d/S??* with "start".
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
action=${1:-status}
case "$action" in
    start|boot) exec /usr/bin/python3 /opt/risense-ap/apctl.py boot ;;
    stop|status|check) exec /usr/bin/python3 /opt/risense-ap/apctl.py "$action" ;;
    *) echo "Usage: $0 {start|stop|status|check}" >&2; exit 1 ;;
esac

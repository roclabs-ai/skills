#!/bin/sh

# Compatibility hook for legacy launchers that still call restart.sh.
exec /etc/init.d/wash-panel start

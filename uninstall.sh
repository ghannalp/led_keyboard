#!/bin/sh
# Remove the led_keyboard service. Run: sudo ./uninstall.sh
set -e
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo"; exit 1; }
systemctl disable --now led-keyboard 2>/dev/null || true
rm -f /etc/systemd/system/led-keyboard.service /usr/local/bin/led-keyboard /etc/default/led-keyboard
systemctl daemon-reload
echo "removed"

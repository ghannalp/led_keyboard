#!/bin/sh
# Remove led_keyboard. Run: sudo ./uninstall.sh
# (Claude Code hooks in ~/.claude/settings.json call led-keyboard-notify; remove them by hand if wanted.)
set -e
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo"; exit 1; }
[ -n "$SUDO_USER" ] && systemctl --user -M "$SUDO_USER@" disable --now led-keyboard-bass 2>/dev/null || true  # older installs
systemctl disable --now led-keyboard 2>/dev/null || true
rm -f /etc/systemd/system/led-keyboard.service /etc/systemd/user/led-keyboard-bass.service \
      /usr/local/bin/led-keyboard /usr/local/bin/led-keyboard-bass /usr/local/bin/led-keyboard-notify \
      /etc/default/led-keyboard
systemctl daemon-reload
echo "removed"

#!/bin/sh
# Install led_keyboard as a systemd service. Run: sudo ./install.sh
# Settings live in /etc/default/led-keyboard (edit, then: sudo systemctl restart led-keyboard)
set -e
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo"; exit 1; }
cd "$(dirname "$0")"

install -m 755 led_keyboard.py /usr/local/bin/led-keyboard

[ -f /etc/default/led-keyboard ] || cat > /etc/default/led-keyboard <<'EOF'
# Options: --mode letter|cycle|fixed  --hue 0-360  --fade SECONDS  --idle PERCENT  --external
LED_KEYBOARD_ARGS="--mode letter --fade 0.9 --idle 8"
EOF

cat > /etc/systemd/system/led-keyboard.service <<'EOF'
[Unit]
Description=Flash keyboard backlight on key press
After=systemd-modules-load.service

[Service]
EnvironmentFile=/etc/default/led-keyboard
ExecStart=/usr/bin/python3 -I /usr/local/bin/led-keyboard $LED_KEYBOARD_ARGS
Restart=on-failure
Nice=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now led-keyboard
systemctl --no-pager --lines=3 status led-keyboard

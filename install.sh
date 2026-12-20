#!/bin/sh
# Install led_keyboard. Run: sudo ./install.sh
#   led-keyboard       root system service: typing flash, Caps Lock, temperature, battery, breathing
#   led-keyboard-bass  user service: sends speaker bass level to the daemon
#   led-keyboard-notify  helper used by Claude Code hooks
# Settings live in /etc/default/led-keyboard (edit, then: sudo systemctl restart led-keyboard)
set -e
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo"; exit 1; }
cd "$(dirname "$0")"

install -m 755 led_keyboard.py /usr/local/bin/led-keyboard
install -m 755 led_keyboard_bass.py /usr/local/bin/led-keyboard-bass
install -m 755 led-keyboard-notify /usr/local/bin/led-keyboard-notify

[ -f /etc/default/led-keyboard ] || cat > /etc/default/led-keyboard <<'EOF'
# See all options: python3 /usr/local/bin/led-keyboard --help
# --mode speed|letter|cycle|fixed  --hue 0-360  --fade S  --idle %  --smooth S
# --breathe-after S (0=off)  --breathe-max %  --no-caps  --no-temp  --battery-low % (0=off)
# --bass-hue 0-360  --external
LED_KEYBOARD_ARGS="--mode speed --fade 0.9 --idle 8"
EOF

cat > /etc/systemd/system/led-keyboard.service <<'EOF'
[Unit]
Description=Reactive keyboard backlight
After=systemd-modules-load.service

[Service]
EnvironmentFile=/etc/default/led-keyboard
ExecStart=/usr/bin/python3 -I /usr/local/bin/led-keyboard $LED_KEYBOARD_ARGS
Restart=on-failure
Nice=5

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/user/led-keyboard-bass.service <<'EOF'
[Unit]
Description=Send speaker bass level to led-keyboard
After=pulseaudio.service pipewire-pulse.service

[Service]
ExecStart=/usr/bin/python3 -I /usr/local/bin/led-keyboard-bass
Restart=always
RestartSec=5
Nice=5

[Install]
WantedBy=default.target
EOF

systemctl daemon-reload
systemctl enable --now led-keyboard
systemctl --no-pager --lines=3 status led-keyboard || true

if [ -n "$SUDO_USER" ]; then
  systemctl --user -M "$SUDO_USER@" daemon-reload
  systemctl --user -M "$SUDO_USER@" enable --now led-keyboard-bass \
    && echo "bass detector running for $SUDO_USER" \
    || echo "start the bass detector yourself: systemctl --user enable --now led-keyboard-bass"
fi

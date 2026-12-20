# led_keyboard

A reactive keyboard backlight for Linux laptops with a **single-zone RGB keyboard** driven by the
[TUXEDO keyboard driver](https://github.com/tuxedocomputers/tuxedo-drivers) (Clevo-based machines; tested on a
Monster Abra A7 V12.4, Ubuntu, kernel 6.8).

A single-zone keyboard lights every key in one color, so per-key ripples are not possible. Instead, the whole keyboard reacts:

| Event | Light |
|---|---|
| Typing | flash on every key press; color follows typing speed: slow blue → green → yellow → fast red |
| Caps Lock switched on / off | instant orange / blue flash |
| Idle | orange while Caps Lock is on, otherwise CPU temperature (cool blue → hot red); slow "breathing" after 8 s |
| Battery ≤ 15 % and discharging | red double blink, once a minute |
| Charger plugged in | one long green pulse |
| Claude Code finished / waiting for approval | green double blink / amber triple blink (via hooks) |

Pure Python standard library, no extra packages. Key presses are only turned into a color; nothing is stored or logged.

## Requirements
- `/sys/class/leds/rgb:kbd_backlight` with `multi_intensity` (provided by `tuxedo_keyboard` / `tuxedo-drivers`)
- Python 3, systemd

## Install
```bash
sudo ./install.sh
```
This installs `/usr/local/bin/led-keyboard`, a root systemd service `led-keyboard`, and the helper `led-keyboard-notify`.

Settings live in `/etc/default/led-keyboard`; see all options with `python3 led_keyboard.py --help`, then
`sudo systemctl restart led-keyboard`.

Useful options: `--mode speed|letter|cycle|fixed`, `--fade`, `--idle`, `--smooth`, `--breathe-after` (0 = off),
`--breathe-fps`, `--no-caps`, `--no-temp`, `--battery-low` (0 = off), `--external` (also react to USB keyboards).

Try it without installing (Ctrl-C restores the previous light):
```bash
sudo python3 -I led_keyboard.py
```
Measure how fast your backlight can be written: `sudo python3 led_keyboard.py --bench`.

## Claude Code hooks (optional)
Add to `~/.claude/settings.json`:
```json
"hooks": {
  "Stop": [{"hooks": [{"type": "command", "command": "/usr/local/bin/led-keyboard-notify claude-done"}]}],
  "Notification": [{"hooks": [{"type": "command", "command": "/usr/local/bin/led-keyboard-notify claude-wait"}]}]
}
```
Any program can trigger a pattern: `led-keyboard-notify claude-done|claude-wait|battery-low|plugged`
(sends a datagram to `/run/led-keyboard.sock`).

## Notes
- Each backlight write costs about 10 ms on this hardware (EC/WMI), so updates are capped (30/s while flashing,
  8/s while breathing). Idle CPU use is about 3 %; use `--breathe-after 0` to disable breathing.
- The service runs as root because it reads `/dev/input` and writes `/sys`.

## Uninstall
```bash
sudo ./uninstall.sh
```
Remove the hooks from `~/.claude/settings.json` by hand if you added them.

## License
MIT

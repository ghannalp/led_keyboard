#!/usr/bin/env python3
"""Reactive single-zone RGB keyboard backlight daemon.

Target: Clevo/TUXEDO-driver laptops (tested on Monster Abra A7 V12.4) that expose
/sys/class/leds/rgb:kbd_backlight (multi_intensity = "R G B", brightness 0..255).

Layers, highest priority first:
  notifications (Claude done/waiting, battery low, charger plugged)  -> blink patterns
  typing flash (color by typing speed / key / cycle / fixed)          -> flash + fade
  bass pulses (sent by led_keyboard_bass.py over the socket)          -> brightness follows bass
  idle (Caps Lock orange > CPU temperature color > --hue), breathing after a pause

Pure standard library. Needs root (reads /dev/input, writes /sys).
Privacy: key codes are only turned into a color; nothing is stored or logged.
Other programs talk to it through the datagram socket /run/led-keyboard.sock:
  "bass 0.73"  "notify claude-done"  "notify claude-wait"
"""
import argparse
import colorsys
import glob
import math
import os
import select
import signal
import socket
import struct
import sys
import time

LED = "/sys/class/leds/rgb:kbd_backlight"
SOCK = "/run/led-keyboard.sock"
EVENT_FMT = "llHHi"  # struct input_event on 64-bit Linux
EVENT_SIZE = struct.calcsize(EVENT_FMT)
EV_KEY = 1

# name -> list of (hue, on seconds, off seconds)
PATTERNS = {
    "claude-done": [(130, 0.15, 0.12)] * 2,   # green double blink
    "claude-wait": [(40, 0.15, 0.12)] * 3,    # amber triple blink
    "battery-low": [(0, 0.25, 0.2)] * 2,      # red double blink
    "plugged": [(120, 0.7, 0.1)],             # one long green pulse
}
CAPS_HUE = 28


def read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def lerp_stops(x, stops):
    """Piecewise-linear map through [(x, y), ...] sorted by x, clamped."""
    if x <= stops[0][0]:
        return stops[0][1]
    for (x0, y0), (x1, y1) in zip(stops, stops[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return stops[-1][1]


def speed_hue(keys_per_sec):
    # slow blue -> green -> yellow -> red when fast (~5 chars/word: 9 keys/s ~ 108 wpm)
    return lerp_stops(keys_per_sec, [(0, 220), (3, 120), (6, 55), (9, 0)])


def temp_hue(celsius):
    return lerp_stops(celsius, [(45, 220), (65, 120), (80, 50), (90, 0)])


def key_hue(code):
    return (code * 137) % 360  # well-spread hue per physical key


def hue_rgb(hue):
    r, g, b = colorsys.hsv_to_rgb((hue % 360) / 360.0, 1.0, 1.0)
    return (int(r * 255), int(g * 255), int(b * 255))


def hue_step(cur, target, k):
    """Move hue toward target along the shorter arc; k in 0..1."""
    diff = ((target - cur + 540) % 360) - 180
    return (cur + diff * k) % 360, abs(diff)


def find_keyboards(include_external):
    """Return /dev/input/eventN paths of real keyboards."""
    devs, block = [], {}
    with open("/proc/bus/input/devices") as f:
        for line in f.read().split("\n") + [""]:
            if line.startswith("N: Name="):
                block["name"] = line[8:].strip().strip('"')
            elif line.startswith("H: Handlers="):
                block["handlers"] = line[12:].split()
            elif line.startswith("B: EV="):
                block["ev"] = int(line[6:], 16)
            elif not line.strip() and block:
                name, handlers = block.get("name", ""), block.get("handlers", [])
                ev = [h for h in handlers if h.startswith("event")]
                is_kbd = "kbd" in handlers and block.get("ev", 0) & 0x100000  # EV_REP: real keyboards repeat
                builtin = name == "AT Translated Set 2 keyboard"
                if ev and is_kbd and (builtin or (include_external and "TUXEDO" not in name)):
                    devs.append("/dev/input/" + ev[0])
                block = {}
    return devs


class Backlight:
    def __init__(self, led=LED):
        self.led = led
        self.saved = (read(os.path.join(led, "multi_intensity")), read(os.path.join(led, "brightness")))
        self.rgb = None
        self.level = None

    def _write(self, name, value):
        with open(os.path.join(self.led, name), "w") as f:
            f.write(value)

    def color(self, rgb):
        if rgb != self.rgb:
            self._write("multi_intensity", "%d %d %d" % rgb)
            self.rgb = rgb

    def brightness(self, level):
        level = max(0, min(255, int(round(level))))
        if level != self.level:
            self._write("brightness", str(level))
            self.level = level

    def restore(self):
        self._write("multi_intensity", self.saved[0])
        self._write("brightness", self.saved[1])


class Sensors:
    """Caps Lock (every tick), temperature and battery (every 2 s)."""

    def __init__(self):
        self.caps_paths = glob.glob("/sys/class/leds/*::capslock/brightness")
        self.temp_path = None
        for h in glob.glob("/sys/class/hwmon/hwmon*"):
            if read(h + "/name") == "coretemp":
                self.temp_path = h + "/temp1_input"
        bats = glob.glob("/sys/class/power_supply/BAT*")
        self.bat = bats[0] if bats else None
        acs = glob.glob("/sys/class/power_supply/AC*") + glob.glob("/sys/class/power_supply/ADP*")
        self.ac = acs[0] if acs else None
        self.temp = None
        self.capacity = None
        self.discharging = False
        self.ac_online = None
        self.next_poll = 0.0

    def caps(self):
        return any(read(p, "0") not in ("0", None) for p in self.caps_paths)

    def poll(self, now):
        """Return list of events: 'plugged'."""
        events = []
        if now < self.next_poll:
            return events
        self.next_poll = now + 2.0
        if self.temp_path:
            t = read(self.temp_path)
            if t:  # smooth: package temperature jumps by 10+ C in a second
                c = int(t) / 1000.0
                self.temp = c if self.temp is None else self.temp * 0.8 + c * 0.2
        if self.bat:
            cap = read(self.bat + "/capacity")
            self.capacity = int(cap) if cap else None
            self.discharging = read(self.bat + "/status") == "Discharging"
        if self.ac:
            online = read(self.ac + "/online") == "1"
            if self.ac_online is False and online:
                events.append("plugged")
            self.ac_online = online
        return events


def bench(bl, n=200):
    t0 = time.perf_counter()
    for i in range(n):
        bl.brightness(255 if i % 2 else 0)
    dt = time.perf_counter() - t0
    print("brightness writes: %.0f per second (%.2f ms each)" % (n / dt, dt / n * 1000))
    t0 = time.perf_counter()
    for i in range(n):
        bl.color(hue_rgb(i * 7 % 360))
    dt = time.perf_counter() - t0
    print("color writes:      %.0f per second (%.2f ms each)" % (n / dt, dt / n * 1000))


def enqueue(notif, name, now):
    """Append a blink pattern after whatever is already queued."""
    t = max(now, notif[-1][2]) if notif else now
    for hue, on, off in PATTERNS[name]:
        notif.append((hue, t + on, t + on + off))
        t += on + off


def open_socket():
    try:
        os.unlink(SOCK)
    except FileNotFoundError:
        pass
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    s.bind(SOCK)
    os.chmod(SOCK, 0o666)  # any local user may send effects; it can only blink the keyboard
    s.setblocking(False)
    return s


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--mode", choices=["speed", "letter", "cycle", "fixed"], default="speed",
                   help="typing color: speed (blue slow .. red fast), letter (own color per key), "
                        "cycle (next color each press), fixed (--hue)")
    p.add_argument("--hue", type=float, default=185, help="hue 0-360 for fixed mode and idle color")
    p.add_argument("--fade", type=float, default=0.9, help="flash fade-out seconds")
    p.add_argument("--idle", type=float, default=8, help="idle brightness percent (0 = off)")
    p.add_argument("--smooth", type=float, default=0.25, help="color transition seconds (0 = instant)")
    p.add_argument("--breathe-after", type=float, default=8, help="start breathing after N idle seconds (0 = never)")
    p.add_argument("--breathe-max", type=float, default=35, help="breathing peak brightness percent")
    p.add_argument("--breathe-period", type=float, default=4, help="seconds per breath")
    p.add_argument("--no-caps", action="store_true", help="no orange tint while Caps Lock is on")
    p.add_argument("--no-temp", action="store_true", help="idle color does not follow CPU temperature")
    p.add_argument("--battery-low", type=int, default=15, help="blink red at or below this percent (0 = off)")
    p.add_argument("--bass-hue", type=float, default=285, help="hue of bass pulses")
    p.add_argument("--fps", type=float, default=30, help="max backlight updates per second")
    p.add_argument("--external", action="store_true", help="also react to USB keyboards")
    p.add_argument("--bench", action="store_true", help="measure backlight write speed and exit")
    a = p.parse_args()

    if os.geteuid() != 0:
        sys.exit("Run as root (sudo).")
    bl = Backlight()

    def stop(*_):
        bl.restore()
        try:
            os.unlink(SOCK)
        except OSError:
            pass
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    if a.bench:
        try:
            bench(bl)
        finally:
            bl.restore()
        return

    paths = find_keyboards(a.external)
    if not paths:
        sys.exit("No keyboard found in /proc/bus/input/devices")
    fds = [os.open(pth, os.O_RDONLY | os.O_NONBLOCK) for pth in paths]
    sock = open_socket()
    sensors = Sensors()
    print("listening on", ", ".join(paths), "and", SOCK, flush=True)

    idle = a.idle / 100.0
    frame = 1.0 / a.fps
    start = time.monotonic()
    last_press = None           # time of last key press
    presses = []                # recent press times for speed
    type_hue = a.hue
    cycle_hue = 0.0
    bass_level, bass_t = 0.0, -10.0
    notif = []                  # [(hue, t_on_end, t_off_end)]
    next_battery_blink = 0.0
    cur_hue = a.hue
    last_tick = start
    busy = True

    while True:
        now = time.monotonic()
        idle_for = now - (last_press if last_press is not None else start)
        breathing = a.breathe_after > 0 and idle_for > a.breathe_after
        timeout = frame if busy else (1 / 15.0 if breathing else 0.5)
        ready, _, _ = select.select(fds + [sock], [], [], timeout)
        now = time.monotonic()

        for fd in ready:
            if fd is sock:
                while True:
                    try:
                        msg = sock.recv(256).decode("ascii", "ignore").split()
                    except BlockingIOError:
                        break
                    if len(msg) == 2 and msg[0] == "bass":
                        try:
                            bass_level, bass_t = max(0.0, min(1.0, float(msg[1]))), now
                        except ValueError:
                            pass
                    elif len(msg) == 2 and msg[0] == "notify" and msg[1] in PATTERNS:
                        enqueue(notif, msg[1], now)
                continue
            try:
                data = os.read(fd, EVENT_SIZE * 64)
            except BlockingIOError:
                continue
            for off in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
                _, _, etype, code, value = struct.unpack_from(EVENT_FMT, data, off)
                if etype == EV_KEY and value == 1:  # press only, not repeat/release
                    presses.append(now)
                    if a.mode == "speed":
                        presses = [t for t in presses if now - t < 2.0]
                        span = max(now - presses[0], 0.6)  # avoid huge rates from 2 quick presses
                        type_hue = speed_hue((len(presses) - 1) / span)
                    elif a.mode == "letter":
                        type_hue = key_hue(code)
                    elif a.mode == "cycle":
                        cycle_hue = (cycle_hue + 47) % 360
                        type_hue = cycle_hue
                    else:
                        type_hue = a.hue
                    last_press = now

        # Sensors -> events
        for ev in sensors.poll(now):
            enqueue(notif, ev, now)
        if (a.battery_low and sensors.discharging and sensors.capacity is not None
                and sensors.capacity <= a.battery_low and now >= next_battery_blink):
            next_battery_blink = now + 60
            enqueue(notif, "battery-low", now)

        # Idle base
        if not a.no_caps and sensors.caps():
            base_hue = CAPS_HUE
        elif not a.no_temp and sensors.temp is not None:
            base_hue = temp_hue(sensors.temp)
        else:
            base_hue = a.hue
        idle_for = now - (last_press if last_press is not None else start)
        level = idle
        if a.breathe_after > 0 and idle_for > a.breathe_after:
            ph = (idle_for - a.breathe_after) / a.breathe_period
            level = idle + (a.breathe_max / 100.0 - idle) * (0.5 - 0.5 * math.cos(2 * math.pi * ph))
        target_hue = base_hue

        # Bass layer
        bass_on = now - bass_t < 0.3 and bass_level > 0.03
        if bass_on:
            target_hue = a.bass_hue
            level = max(level, 0.08 + 0.92 * bass_level)

        # Typing flash layer
        flashing = last_press is not None and idle_for < a.fade
        if flashing:
            peak = 1.0 - idle_for / a.fade
            level = max(level, peak * peak * 0.4 + peak * 0.6)
            target_hue = type_hue

        # Smooth color transition
        dt = now - last_tick
        last_tick = now
        k = 1.0 if a.smooth <= 0 else min(1.0, dt / a.smooth * 3)
        cur_hue, gap = hue_step(cur_hue, target_hue, k)

        # Notification layer overrides everything: steps run back to back
        notif = [n for n in notif if n[2] > now]
        out_hue = cur_hue
        if notif:
            hue, on_end, _ = notif[0]
            if now < on_end:
                out_hue, level = hue, 1.0
            else:
                level = 0.0

        bl.color(hue_rgb(out_hue))
        bl.brightness(level * 255)
        busy = bool(flashing or bass_on or notif or gap > 1.0)


if __name__ == "__main__":
    main()

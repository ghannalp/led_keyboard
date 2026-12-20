#!/usr/bin/env python3
"""Flash the whole single-zone RGB keyboard backlight on every key press.

Target: Clevo/TUXEDO-driver laptops (tested on Monster Abra A7 V12.4) that expose
/sys/class/leds/rgb:kbd_backlight (multi_intensity = "R G B", brightness 0..255).

Pure standard library. Needs root (reads /dev/input, writes /sys).
Privacy: key codes are only turned into a color; nothing is stored or logged.
"""
import argparse
import colorsys
import os
import select
import signal
import struct
import sys
import time

LED = "/sys/class/leds/rgb:kbd_backlight"
EVENT_FMT = "llHHi"  # struct input_event on 64-bit Linux
EVENT_SIZE = struct.calcsize(EVENT_FMT)
EV_KEY = 1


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
    def __init__(self):
        self.saved = (self._read("multi_intensity"), self._read("brightness"))
        self.rgb = None
        self.level = None

    def _read(self, name):
        with open(os.path.join(LED, name)) as f:
            return f.read().strip()

    def _write(self, name, value):
        with open(os.path.join(LED, name), "w") as f:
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


def hue_rgb(hue):
    r, g, b = colorsys.hsv_to_rgb(hue / 360.0, 1.0, 1.0)
    return (int(r * 255), int(g * 255), int(b * 255))


def key_hue(code):
    """Stable, well-spread hue per physical key."""
    return (code * 137) % 360  # golden-angle-ish spacing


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


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode", choices=["letter", "cycle", "fixed"], default="letter",
                   help="letter: own color per key; cycle: next color each press; fixed: --hue")
    p.add_argument("--hue", type=float, default=185, help="hue 0-360 for fixed mode")
    p.add_argument("--fade", type=float, default=0.9, help="fade-out seconds")
    p.add_argument("--idle", type=float, default=8, help="idle brightness percent (0 = off)")
    p.add_argument("--fps", type=float, default=60, help="max backlight updates per second")
    p.add_argument("--external", action="store_true", help="also react to USB keyboards")
    p.add_argument("--bench", action="store_true", help="measure backlight write speed and exit")
    a = p.parse_args()

    if os.geteuid() != 0:
        sys.exit("Run as root (sudo).")
    bl = Backlight()

    def stop(*_):
        bl.restore()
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
    print("listening on", ", ".join(paths), flush=True)

    idle = a.idle / 100.0
    last_press, cycle_hue = None, 0.0
    bl.color(hue_rgb(a.hue))
    bl.brightness(idle * 255)
    frame = 1.0 / a.fps

    while True:
        # Sleep until a key event, or one frame while fading.
        fading = last_press is not None and time.monotonic() - last_press < a.fade
        ready, _, _ = select.select(fds, [], [], frame if fading else None)
        for fd in ready:
            try:
                data = os.read(fd, EVENT_SIZE * 64)
            except BlockingIOError:
                continue
            for off in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
                _, _, etype, code, value = struct.unpack_from(EVENT_FMT, data, off)
                if etype == EV_KEY and value == 1:  # press only, not repeat/release
                    if a.mode == "letter":
                        hue = key_hue(code)
                    elif a.mode == "cycle":
                        cycle_hue = (cycle_hue + 47) % 360
                        hue = cycle_hue
                    else:
                        hue = a.hue
                    bl.color(hue_rgb(hue))
                    last_press = time.monotonic()

        if last_press is not None:
            peak = max(0.0, 1.0 - (time.monotonic() - last_press) / a.fade)
            v = max(peak * peak * 0.4 + peak * 0.6, idle)
            bl.brightness(v * 255)


if __name__ == "__main__":
    main()

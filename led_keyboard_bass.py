#!/usr/bin/env python3
"""Bass detector for led-keyboard.

Runs as the desktop user (audio lives in the user session), records what the
speakers play (the default sink's monitor) with `parec`, keeps only the bass
(low-pass ~150 Hz) and sends its loudness 0..1 to the root daemon over
/run/led-keyboard.sock as "bass 0.73". Nothing is recorded to disk; the
microphone is not used. Pure standard library.
"""
import argparse
import array
import math
import socket
import subprocess
import sys
import time

SOCK = "/run/led-keyboard.sock"
RATE = 4000      # Hz; plenty for <200 Hz content and cheap to filter in Python
BLOCK = RATE // 40  # 25 ms per update


def lowpass_coeffs(fc, rate, q=0.707):
    """RBJ biquad low-pass."""
    w = 2 * math.pi * fc / rate
    alpha = math.sin(w) / (2 * q)
    cw = math.cos(w)
    a0 = 1 + alpha
    b0 = (1 - cw) / 2 / a0
    return b0, 2 * b0, b0, -2 * cw / a0, (1 - alpha) / a0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cutoff", type=float, default=150, help="bass cutoff Hz")
    p.add_argument("--gate", type=float, default=0.004, help="below this raw level counts as silence")
    p.add_argument("--debug", action="store_true", help="print a level bar instead of sending")
    a = p.parse_args()

    b0, b1, b2, a1, a2 = lowpass_coeffs(a.cutoff, RATE)
    # two cascaded biquads = steeper slope, keeps vocals/hi-hats out
    st = [[0.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 0.0]]
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)

    while True:
        proc = subprocess.Popen(
            ["parec", "-d", "@DEFAULT_MONITOR@", "--format=s16le", "--rate=%d" % RATE,
             "--channels=1", "--latency-msec=25"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        peak = 0.05   # slowly adapting loudest bass seen, for auto gain
        env = 0.0
        try:
            while True:
                raw = proc.stdout.read(BLOCK * 2)
                if len(raw) < BLOCK * 2:
                    break
                samples = array.array("h", raw)
                acc = 0.0
                for s in samples:
                    x = s / 32768.0
                    for f in st:  # f = [x1, x2, y1, y2]
                        y = b0 * x + b1 * f[0] + b2 * f[1] - a1 * f[2] - a2 * f[3]
                        f[1], f[0], f[3], f[2] = f[0], x, f[2], y
                        x = y
                    acc += x * x
                rms = math.sqrt(acc / len(samples))
                peak = max(rms, peak * 0.998, 0.02)          # ~12 s to forget a loud part
                level = 0.0 if rms < a.gate else min(1.0, rms / peak)
                level = level ** 2                            # make kicks stand out from rumble
                env = level if level > env else env * 0.75    # fast attack, quick release
                if a.debug:
                    print("%6.4f %s" % (rms, "#" * int(env * 50)), flush=True)
                elif env > 0.03:
                    try:
                        sock.sendto(("bass %.3f" % env).encode(), SOCK)
                    except OSError:
                        pass  # daemon not running; keep listening
        finally:
            proc.kill()
        time.sleep(2)  # audio server restarted or sink changed: reconnect


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)

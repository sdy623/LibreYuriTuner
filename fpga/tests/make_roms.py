"""Fixed tables for the B2 one-shot z^8 CFO survey and receive NCO."""
import argparse
import math
from pathlib import Path

LOGN = 12
N = 1 << LOGN


def write(dest, name, values, width):
    with (dest / name).open("x", encoding="ascii", newline="\n") as f:
        for data in values:
            f.write(f"{data:0{width}x}\n")


def complex_rom(n, scale):
    for k in range(n):
        a = 2 * math.pi * k / n
        yield ((round(scale * math.cos(a)) & 65535) << 16) | (round(scale * math.sin(a)) & 65535)


def power_rom(radius):
    for x in range(64):
        for y in range(64):
            theta = 8 * math.atan2(y, x)
            amplitude = 127 * min(1, math.hypot(x, y) / radius)**8
            yield ((round(amplitude * math.cos(theta)) & 255) << 8) | (round(amplitude * math.sin(theta)) & 255)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--clip-radius", type=float, default=26)
    a = p.parse_args()
    a.dest.mkdir(parents=True, exist_ok=True)
    write(a.dest, "b2cfo_p8.mem", power_rom(a.clip_radius), 4)
    # FFT stores the positive sine; the butterfly conjugates it.
    write(a.dest, "b2cfo_twiddle.mem", (v for i, v in enumerate(complex_rom(N, 16384)) if i < N//2), 8)
    write(a.dest, "b2cfo_nco.mem", complex_rom(1024, 16384), 8)
    write(a.dest, "b2cfo_hann.mem", (round(255 * (1 - math.cos(2*math.pi*k/N))/2) for k in range(N)), 2)

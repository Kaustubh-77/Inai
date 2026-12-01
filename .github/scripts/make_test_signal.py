#!/usr/bin/env python3
"""Writes a synthetic test signal for the emulator's virtual microphone (Prompt 16, CI only).

Bursts of a harmonic tone (fundamental 180 Hz with decaying harmonics, slow amplitude
modulation, speech-band energy) separated by silence, so the native energy VAD sees repeated
speech onsets and silence boundaries. It is not speech and contains no recording of anyone.
16 kHz, mono, 16-bit PCM WAV. Standard library only.

Usage: make_test_signal.py OUT.wav [seconds]
"""

import math
import struct
import sys
import wave

RATE = 16_000
BURST_S = 1.6
PAUSE_S = 0.9
AMPLITUDE = 0.45  # of full scale, about -7 dBFS peak


def sample(t: float) -> float:
    envelope = 0.6 + 0.4 * math.sin(2 * math.pi * 3.0 * t)  # syllable-like modulation
    value = sum(math.sin(2 * math.pi * 180.0 * k * t) / k for k in range(1, 9))
    return AMPLITUDE * envelope * value / 2.7


def main() -> int:
    out = sys.argv[1]
    total_s = float(sys.argv[2]) if len(sys.argv) > 2 else 120.0
    cycle = BURST_S + PAUSE_S
    frames = bytearray()
    for n in range(int(total_s * RATE)):
        t = n / RATE
        in_burst = (t % cycle) < BURST_S
        v = sample(t) if in_burst else 0.0
        frames += struct.pack("<h", max(-32767, min(32767, int(v * 32767))))
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    return 0


if __name__ == "__main__":
    sys.exit(main())

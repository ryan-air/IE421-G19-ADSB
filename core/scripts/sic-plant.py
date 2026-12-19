#!/usr/bin/env python3
"""Plant known DF17 replies under decoded ones, to measure what adsb-sic recovers.

    sic-plant.py plant IQ FORMAT DONORS.csv REL_DB OUT_IQ TRUTH.csv [--seed N] [--min-snr DB]
    sic-plant.py score TRUTH.csv DECODED.beast [...]

plant: copies IQ (cs16 or sc16q11, interleaved little-endian int16) to
OUT_IQ and adds one DF17 reply (address F000xx, random ME, correct CRC,
ideal 0.5 us pulses, random carrier offset within +-100 kHz and phase) under
each chosen donor: a DF17 row of adsb-sic --donor-csv with snr_db >=
--min-snr, at least 2 ms after the previous chosen one. The planted reply
starts 8-100 us after the donor's preamble and is REL_DB below the donor's
pulse level (mean of the top quarter of magnitudes over 120 us). TRUTH.csv
gets one row per planted reply (address, start sample, level, bits).

score: per Beast file, how many planted replies were decoded (same address,
start within 3 samples). Exit status 0.

Pure Python (no NumPy): only the samples around each planted reply are read
and rewritten.
"""
import argparse
import cmath
import csv
import math
import os
import random
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from beast_frames import beast_frames  # noqa: E402

FS = 2.4e6
SPU = FS / 1e6
SCALE = {"cs16": 32768.0, "sc16q11": 2048.0}


def crc24(bits):
    """Mode S CRC remainder of an 88-bit message (bit list)."""
    reg = int("".join(map(str, bits)), 2) << 24
    poly = 0x1FFF409
    for i in range(len(bits) - 1, -1, -1):
        if reg >> (i + 24) & 1:
            reg ^= poly << i
    return reg & 0xFFFFFF


def intervals(bits):
    """Pulse intervals in us from the preamble start."""
    iv = [(0, 0.5), (1, 1.5), (3.5, 4), (4.5, 5)]
    for j, b in enumerate(bits):
        a = 8 + j + (0 if b else 0.5)
        iv.append((a, a + 0.5))
    return iv


def plant(args):
    rng = random.Random(args.seed)
    scale = SCALE[args.format]
    full = 2047.0 if args.format == "sc16q11" else 32767.0
    size = os.path.getsize(args.iq)
    n_samples = size // 4
    rows = [r for r in csv.DictReader(open(args.donors))
            if r["df"] == "17" and float(r["snr_db"]) >= args.min_snr]
    rows.sort(key=lambda r: float(r["sample_pos"]))
    chosen, last = [], -1e18
    for r in rows:
        p = float(r["sample_pos"])
        if p - last >= 2000 * SPU and 1000 < p < n_samples - 1000:
            chosen.append(p)
            last = p
    shutil.copyfile(args.iq, args.out)
    out = []
    with open(args.out, "r+b") as f:
        for i, p in enumerate(chosen):
            lo = int(p) - 2
            hi = int(p + 230 * SPU) + 4
            f.seek(4 * lo)
            raw = struct.unpack("<%dh" % (2 * (hi - lo)), f.read(4 * (hi - lo)))
            y = [complex(raw[2 * k], raw[2 * k + 1]) / scale for k in range(hi - lo)]
            seg = sorted(abs(v) for v in y[2:2 + int(120 * SPU)])
            top = seg[-len(seg) // 4:]
            amp = sum(top) / len(top) * 10 ** (-args.rel_db / 20)
            icao = 0xF00000 + i
            payload = [1, 0, 0, 0, 1, 1, 0, 1] + [int(b) for b in format(icao, "024b")]
            payload += [rng.randrange(2) for _ in range(56)]
            bits = payload + [int(b) for b in format(crc24(payload), "024b")]
            s0 = p + rng.uniform(8, 100) * SPU
            w = 2 * math.pi * rng.uniform(-100e3, 100e3) / FS or 1e-12
            ph = cmath.exp(1j * rng.uniform(0, 2 * math.pi))
            for a_us, b_us in intervals(bits):
                a = s0 + a_us * SPU
                b = s0 + b_us * SPU
                for k in range(int(math.floor(a + 0.5)), int(math.floor(b + 0.5)) + 1):
                    u0, u1 = max(a, k - 0.5), min(b, k + 0.5)
                    if u1 > u0:
                        y[k - lo] += amp * ph * (cmath.exp(1j * w * u1) - cmath.exp(1j * w * u0)) / (1j * w)
            packed = []
            for v in y:
                packed.append(int(max(-full, min(full, round(v.real * scale)))))
                packed.append(int(max(-full, min(full, round(v.imag * scale)))))
            f.seek(4 * lo)
            f.write(struct.pack("<%dh" % len(packed), *packed))
            out.append((format(icao, "06X"), s0, args.rel_db, "".join(map(str, bits))))
    with open(args.truth, "w") as t:
        t.write("icao,start_sample,rel_db,bits\n")
        for r in out:
            t.write("%s,%.3f,%.1f,%s\n" % r)
    print("planted %d replies %.1f dB below their donors" % (len(out), args.rel_db))


def score(args):
    truth = list(csv.DictReader(open(args.truth)))
    for path in args.decoded:
        got = {}
        for ts, hexs, _ in beast_frames(open(path, "rb").read()):
            if hexs.startswith("8D") and hexs[2:4] == "F0":
                got.setdefault(hexs[2:8], []).append(ts / 12e6 * FS)
        n = sum(1 for r in truth
                if any(abs(t - float(r["start_sample"])) < 3 for t in got.get(r["icao"], [])))
        print("%s %d/%d" % (path, n, len(truth)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plant")
    p.add_argument("iq")
    p.add_argument("format", choices=sorted(SCALE))
    p.add_argument("donors")
    p.add_argument("rel_db", type=float)
    p.add_argument("out")
    p.add_argument("truth")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--min-snr", type=float, default=25.0)
    s = sub.add_parser("score")
    s.add_argument("truth")
    s.add_argument("decoded", nargs="+")
    a = ap.parse_args()
    plant(a) if a.cmd == "plant" else score(a)


if __name__ == "__main__":
    main()

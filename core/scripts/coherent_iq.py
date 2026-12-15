#!/usr/bin/env python3
"""Offline two-channel coherent ADS-B diversity on a continuous IQ segment."""

import argparse
from bisect import bisect_left
import json
import math
from pathlib import Path
import subprocess
import tempfile
import sys
import time
from collections import defaultdict

import numpy as np

from beast_frames import beast_frames

WAVELENGTH = 299_792_458 / 1_090_000_000
FORMATS = {"cu8": ("u1", 127.5), "cs8": ("i1", 128), "cs16": ("<i2", 32768),
           "sc16q11": ("<i2", 2048), "cf32": ("<f4", 1)}
BLOCK = 65536


def read_iq(path, fmt, limit):
    dtype_name, full_scale = FORMATS[fmt]
    dtype = np.dtype(dtype_name)
    stride = 2 * dtype.itemsize
    size = path.stat().st_size
    if not size or size % stride or size // stride > limit:
        raise ValueError("input must contain complete samples within --max-samples")
    iq = np.fromfile(path, dtype=dtype).astype("<f4").view("<c8")
    if not np.isfinite(iq).all():
        raise ValueError("input has nonfinite IQ")
    iq -= complex(np.median(iq.real), np.median(iq.imag))
    iq /= full_scale
    return iq


def alignment(a, b, max_lag):
    """Fit RX2 index = RX1 index + intercept + slope * RX1 index."""
    width = min(BLOCK, (min(len(a), len(b)) - 2 * max_lag) // 12)
    if width < 256:
        raise ValueError("segment too short to estimate timing")
    positions = np.linspace(max_lag, min(len(a), len(b)) - max_lag - width, 12, dtype=int)
    anchors = []
    for start in positions:
        x = np.abs(a[start:start + width]).astype(float)
        y = np.abs(b[start - max_lag:start + width + max_lag]).astype(float)
        x -= x.mean()
        xn = np.linalg.norm(x)
        if xn == 0:
            continue
        sums = np.r_[0, np.cumsum(y)]
        squares = np.r_[0, np.cumsum(y * y)]
        energy = squares[width:] - squares[:-width] - (sums[width:] - sums[:-width]) ** 2 / width
        corr = np.correlate(y, x, mode="valid") / (xn * np.sqrt(np.maximum(energy, 1e-30)))
        peak = int(np.argmax(corr))
        if peak in (0, len(corr) - 1) or corr[peak] < 0.12:
            continue
        rivals = np.r_[corr[:max(0, peak - 2)], corr[peak + 3:]]
        if len(rivals) and corr[peak] - max(rivals) < 0.04:
            continue
        left, center, right = corr[peak - 1:peak + 2]
        fraction = (right - left) / (2 * (2 * center - left - right))
        anchors.append((float(start + width / 2), float(peak - max_lag + fraction), float(center)))
    if len(anchors) < 5:
        raise ValueError("timing unidentifiable: fewer than five distinct envelope anchors")
    x, y, quality = np.array(anchors).T
    slope, offset = np.polyfit(x, y, 1)
    residual = float(np.max(np.abs(y - (offset + slope * x))))
    if np.ptp(x) < min(len(a), len(b)) / 2 or residual > 0.4:
        raise ValueError("inconsistent timing anchors; split at gaps, resets, or delay changes")
    return float(offset), float(slope), {"anchors": anchors, "max_residual_samples": residual,
                                         "min_correlation": float(min(quality))}


def aligned(a, b, offset, slope):
    scale = 1 + slope
    if scale <= 0:
        raise ValueError("invalid sample clock map")
    start = max(0, math.ceil(-offset / scale))
    end = min(len(a), math.floor((len(b) - 1 - offset) / scale) + 1)
    if end - start < BLOCK:
        raise ValueError("insufficient common samples")
    out = np.empty(end - start, dtype=np.complex64)
    for begin in range(start, end, BLOCK):
        stop = min(begin + BLOCK, end)
        p = np.clip(offset + scale * np.arange(begin, stop), 0, len(b) - 1)
        i = np.minimum(p.astype(int), len(b) - 2)
        f = (p - i).astype(np.float32)
        out[begin - start:stop - start] = (1 - f) * b[i] + f * b[i + 1]
    return a[start:end], out, start


def noise_power(x):
    """Median complex noise power scaled to its mean for circular Gaussian IQ."""
    power = float(np.median(np.abs(x) ** 2) / np.log(2))
    if not math.isfinite(power) or power <= 0:
        raise ValueError("noise floor unidentifiable")
    return power


def differential_frequency(a, b, rate, na, nb):
    """Short-lag cross-product phase slope within active, coincident bursts."""
    lag = max(1, round(rate * 8e-6))
    total = 0j
    norm = 0.0
    count = 0
    for i in range(0, len(a), BLOCK):
        x, y = a[i:i + BLOCK], b[i:i + BLOCK]
        active = (abs(x) ** 2 > 5 * na) & (abs(y) ** 2 > 5 * nb)
        z = y * x.conj()
        terms = (z[lag:] * z[:-lag].conj())[active[lag:] & active[:-lag]]
        total += np.sum(terms, dtype=np.complex128)
        norm += np.sum(np.abs(terms), dtype=np.float64)
        count += len(terms)
    coherence = float(abs(total) / norm) if norm else 0.0
    if count < 100 or coherence < 0.65:
        raise ValueError("frequency unidentifiable; supply an independently measured --frequency-hz")
    return float(np.angle(total) * rate / (2 * np.pi * lag)), coherence, count


def rotate(b, rate, frequency, start):
    for i in range(0, len(b), BLOCK):
        last = min(i + BLOCK, len(b))
        b[i:last] *= np.exp(-2j * np.pi * frequency / rate * np.arange(start + i, start + last))


def coherent(a, b, na, nb, phase, ratio=1.0):
    """EGC for ratio 1, or MRC for a measured whitened amplitude ratio."""
    return (a / math.sqrt(na) + (ratio * np.exp(-1j * phase) / math.sqrt(nb)) * b) / math.hypot(1, ratio)


def angles(phase, spacing):
    limit = 2 * np.pi * spacing / WAVELENGTH
    low = math.ceil((-limit - phase) / (2 * np.pi))
    high = math.floor((limit - phase) / (2 * np.pi))
    return [math.degrees(math.asin(np.clip((phase + 2 * np.pi * k) / limit, -1, 1)))
            for k in range(low, high + 1)]


def phase_measurement(a, b, na, nb):
    if len(a) < 32:
        return None
    x = a / math.sqrt(na)
    y = b / math.sqrt(nb)
    active = abs(x) ** 2 + abs(y) ** 2 >= 6
    if np.count_nonzero(active) < 24:
        return None
    x, y = x[active], y[active]
    products = y * x.conj()
    z = np.sum(products)
    px, py = np.sum(abs(x) ** 2), np.sum(abs(y) ** 2)
    if px <= 0 or py <= 0:
        return None
    coherence = float(abs(z) / math.sqrt(px * py))
    first, second = np.array_split(products, 2)
    spread = float(abs(np.angle(np.sum(first) * np.sum(second).conj())))
    if coherence < 0.65 or spread > 0.35:
        return None
    # Subtract one unit of whitened noise power per selected sample. The
    # activity gate makes these descriptive burst estimates, especially at low SNR.
    gain_ratio = math.sqrt(max(1, py - len(y)) / max(1, px - len(x)))
    return float(np.angle(z)), coherence, spread, gain_ratio


def union(*streams, tolerance=20):
    """Keep one copy per payload and time neighborhood, preferring earlier inputs."""
    index = defaultdict(list)
    output = []
    for stream in streams:
        for event in sorted(stream):
            tick, payload, _ = event
            ticks = index[payload]
            i = bisect_left(ticks, tick)
            if (i and tick - ticks[i - 1] <= tolerance) or (i < len(ticks) and ticks[i] - tick <= tolerance):
                continue
            ticks.insert(i, tick)
            output.append(event)
    return sorted(output)


def run(args):
    started = time.monotonic()
    a, b = (read_iq(p, args.format, args.max_samples) for p in (args.rx1, args.rx2))
    if args.delay_samples is None:
        delay, slope, timing = alignment(a, b, args.max_lag)
        timing["source"] = "envelope"
    else:
        delay, slope = args.delay_samples, args.clock_ppm * 1e-6
        timing = {"source": "supplied"}
    timing.update(delay_samples=delay, relative_clock_ppm=slope * 1e6)
    a, b, start = aligned(a, b, delay, slope)
    na, nb = noise_power(a), noise_power(b)
    if args.frequency_hz is None:
        hz, confidence, pairs = differential_frequency(a, b, args.rate, na, nb)
        frequency = {"source": "burst_cross_products", "hz": hz, "coherence": confidence, "pairs": pairs}
    else:
        hz = args.frequency_hz
        frequency = {"source": "supplied", "hz": hz}
    args.output.mkdir()
    streams, decode_seconds = {}, {}
    shift = round(start * 12e6 / args.rate)

    with tempfile.TemporaryDirectory(dir=args.output) as work:
        work = Path(work)

        def decode(name, samples=None, meta=None):
            if samples is not None:
                path = work / "beam.cf32"
                samples.astype("<c8", copy=False).tofile(path)
                source = [str(path), "--format", "cf32", "--rate", str(args.rate)]
            else:
                source = [str(meta)]
            out = work / "decode.beast"
            tick = time.monotonic()
            proc = subprocess.run([str(args.demod.resolve()), *source, "--weak-bits", "0",
                                   "--beast", str(out)], check=True, capture_output=True, text=True)
            decode_seconds[name] = time.monotonic() - tick
            (args.output / (name + ".log")).write_text(proc.stderr)
            streams[name] = [(t + shift, p, s) for t, p, s in beast_frames(out.read_bytes())
                             if len(p) == 28 and int(p[:2], 16) >> 3 == 17]

        decode("rx1", a)
        decode("rx2", b)
        # Run the existing magnitude implementation over the same aligned samples.
        a.tofile(work / "a.cf32")
        b.tofile(work / "b.cf32")
        diversity = Path(__file__).with_name("iq-diversity.py")
        subprocess.run([sys.executable, str(diversity), "combine", str(work / "a.cf32"),
                        str(work / "b.cf32"), "--format", "cf32", "--rate", str(args.rate),
                        "-o", str(work / "magnitude")], check=True)
        decode("magnitude", meta=work / "magnitude.sigmf-meta")
        rotate(b, args.rate, hz, start)
        for i in range(args.beams):
            phase = 2 * np.pi * i / args.beams
            decode(f"beam{i}", (0.01 * coherent(a, b, na, nb, phase, args.weight_ratio)).astype("<c8"))

    streams["ab"] = union(streams["rx1"], streams["rx2"])
    streams["ab_magnitude"] = union(streams["ab"], streams["magnitude"])
    streams["coherent"] = union(*(streams[f"beam{i}"] for i in range(args.beams)))
    streams["ab_coherent"] = union(streams["ab"], streams["coherent"])
    streams["all"] = union(streams["ab_magnitude"], streams["coherent"])
    measurements = []
    for tick, payload, _ in streams["all"]:
        sample = round(tick * args.rate / 12e6) - start
        window = slice(max(0, sample), sample + round(120e-6 * args.rate))
        result = phase_measurement(a[window], b[window], na, nb)
        if result is None:
            continue
        phase, coherence, spread, ratio = result
        row = {"tick": tick, "payload": payload, "phase_rad": phase, "coherence": coherence,
               "split_difference_rad": spread, "whitened_amplitude_ratio": ratio,
               "amplitude_ratio_full_scale": ratio * math.sqrt(nb / na)}
        if args.spacing_m is not None:
            row["angles_deg"] = angles(float(np.angle(np.exp(1j * (phase - args.hardware_phase_rad)))),
                                       args.spacing_m)
        measurements.append(row)
    report = {"timing": timing, "frequency": frequency, "noise_power": [na, nb], "first_sample": start,
              "samples": len(a), "rate": args.rate, "weight_ratio": args.weight_ratio,
              "spacing_m": args.spacing_m, "hardware_phase_rad": args.hardware_phase_rad,
              "beams": args.beams, "decode_seconds": decode_seconds, "streams": streams,
              "phase_measurements": measurements, "runtime_seconds": time.monotonic() - started}
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    # Use the standard Beast boundary so downstream tools can ingest candidates.
    with (args.output / "combined.beast").open("wb") as out:
        for tick, payload, signal in streams["all"]:
            body = tick.to_bytes(6, "big") + bytes((signal,)) + bytes.fromhex(payload)
            out.write(b"\x1a3" + body.replace(b"\x1a", b"\x1a\x1a"))
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("rx1", "rx2", "output"):
        p.add_argument(name, type=Path)
    p.add_argument("--demod", type=Path, required=True)
    p.add_argument("--format", choices=FORMATS, required=True)
    p.add_argument("--rate", type=int, default=2_400_000)
    p.add_argument("--beams", type=int, choices=range(1, 9), default=4, metavar="1..8")
    p.add_argument("--max-samples", type=int, default=12_000_000)
    p.add_argument("--max-lag", type=int, default=48)
    p.add_argument("--delay-samples", type=float, help="externally measured RX2 minus RX1 offset")
    p.add_argument("--clock-ppm", type=float, default=0.0, help="with --delay-samples")
    p.add_argument("--frequency-hz", type=float, help="externally measured RX2 minus RX1 frequency")
    p.add_argument("--weight-ratio", type=float, default=1.0, help="fixed whitened RX2/RX1 amplitude ratio")
    p.add_argument("--spacing-m", type=float)
    p.add_argument("--hardware-phase-rad", type=float, help="RX2 minus RX1 phase at RX1 sample zero")
    args = p.parse_args()
    values = (args.delay_samples, args.clock_ppm, args.frequency_hz, args.weight_ratio,
              args.spacing_m, args.hardware_phase_rad)
    if any(v is not None and not math.isfinite(v) for v in values):
        p.error("calibration values must be finite")
    if (not 2_000_000 <= args.rate <= 100_000_000 or args.max_lag < 2
            or args.max_samples < BLOCK or args.weight_ratio <= 0):
        p.error("invalid sample rate, lag, sample limit, or weight")
    if args.clock_ppm and args.delay_samples is None:
        p.error("--clock-ppm requires --delay-samples")
    if args.spacing_m is not None and (not 0 < args.spacing_m <= 10 or args.hardware_phase_rad is None
                                       or args.frequency_hz is None):
        p.error("AoA needs a spacing in (0, 10] m, measured hardware phase and measured frequency offset")
    try:
        run(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        p.exit(1, f"coherent IQ: {getattr(exc, 'stderr', None) or exc}\n")


if __name__ == "__main__":
    main()

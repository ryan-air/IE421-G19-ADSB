#!/usr/bin/env python3
"""Test two sample-aligned IQ channels and supplement their DF17 decodes."""

import argparse
from bisect import bisect_left
from collections import defaultdict
import json
from pathlib import Path
import sys

from beast_frames import beast_frames


FORMATS = {"cu8": "u1", "cs8": "i1", "cs16": "<i2", "sc16q11": "<i2", "cf32": "<f4"}
BLOCK_SAMPLES = 65536


def combine(args):
    import numpy as np

    dtype = np.dtype(FORMATS[args.format])
    stride = 2 * dtype.itemsize
    size = args.first.stat().st_size
    if size == 0 or size % stride or args.second.stat().st_size != size:
        raise ValueError("Both inputs must contain the same nonzero number of complete complex samples.")
    data = args.output.with_name(args.output.name + ".sigmf-data")
    metadata = args.output.with_name(args.output.name + ".sigmf-meta")

    def normalized_magnitude(raw):
        iq = raw.reshape(-1, 2).astype(np.float32)
        if not np.isfinite(iq).all():
            raise ValueError("IQ samples must be finite.")
        iq -= np.median(iq, axis=0)
        magnitude = np.hypot(iq[:, 0], iq[:, 1])
        noise = np.median(magnitude)
        if noise > 0:
            return magnitude / noise
        return np.zeros_like(magnitude)

    with args.first.open("rb") as first, args.second.open("rb") as second, data.open("xb") as out:
        created_metadata = False
        try:
            remaining = size // stride
            while remaining:
                samples = min(remaining, BLOCK_SAMPLES)
                count = 2 * samples
                raw_a = np.fromfile(first, dtype=dtype, count=count)
                raw_b = np.fromfile(second, dtype=dtype, count=count)
                if len(raw_a) != count or len(raw_b) != count:
                    raise ValueError("An input ended while it was being read.")
                a = normalized_magnitude(raw_a)
                b = normalized_magnitude(raw_b)
                if args.method == "energy":
                    magnitude = np.hypot(a, b) / np.sqrt(2)
                elif args.method == "average":
                    magnitude = (a + b) * 0.5
                else:
                    magnitude = np.maximum(a, b)
                iq = np.zeros((samples, 2), dtype="<f4")
                iq[:, 0] = magnitude * 0.01
                iq.tofile(out)
                remaining -= samples
            if first.read(1) or second.read(1):
                raise ValueError("An input grew while it was being read.")
            out.flush()
            with metadata.open("x", encoding="utf-8") as header:
                created_metadata = True
                json.dump({"global": {"core:version": "1.0.0", "core:datatype": "cf32_le",
                                      "core:num_channels": 1, "core:sample_rate": args.rate,
                                      "core:description": f"Noise-normalized {args.method} diversity magnitude"},
                           "captures": [{"core:sample_start": 0}], "annotations": []}, header, indent=2)
                header.write("\n")
        except BaseException:
            data.unlink()
            if created_metadata:
                metadata.unlink()
            raise


def load_df17(path):
    return sorted((tick, payload, signal) for tick, payload, signal in beast_frames(path.read_bytes())
                  if len(payload) == 28 and int(payload[:2], 16) >> 3 == 17)


def timestamp_index(frames):
    index = defaultdict(list)
    for ticks, payload, _ in frames:
        index[payload].append(ticks)
    return index


def is_near(index, tick, payload, window):
    nearby = index.get(payload, ())
    pos = bisect_left(nearby, tick - window)
    return pos < len(nearby) and nearby[pos] <= tick + window


def supplement(args):
    first, second, combined = map(load_df17, (args.first, args.second, args.combined))
    first_index = timestamp_index(first)
    baseline = sorted(first + [f for f in second if not is_near(first_index, f[0], f[1], args.window_ticks)])
    baseline_index = timestamp_index(baseline)
    confirmation = timestamp_index(load_df17(args.confirm)) if args.confirm else None
    added = []
    last_added = {}
    for frame in combined:
        tick, payload, _ = frame
        if is_near(baseline_index, tick, payload, args.window_ticks):
            continue
        if confirmation is not None and not is_near(confirmation, tick, payload, args.window_ticks):
            continue
        if payload in last_added and tick - last_added[payload] <= args.window_ticks:
            continue
        added.append(frame)
        last_added[payload] = tick
    with args.output.open("xb") as out:
        try:
            for tick, payload, signal in sorted(baseline + added):
                body = tick.to_bytes(6, "big") + bytes([signal]) + bytes.fromhex(payload)
                out.write(b"\x1a3" + body.replace(b"\x1a", b"\x1a\x1a"))
            out.flush()
        except BaseException:
            args.output.unlink()
            raise
    print(f"DF17 A/B union {len(baseline):,}, added {len(added):,}, total {len(baseline) + len(added):,}")


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Expected a positive integer.")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    iq = commands.add_parser("combine", help="Write the diversity magnitude as a SigMF pair.")
    iq.set_defaults(run=combine)
    iq.add_argument("first", type=Path, help="First raw IQ file, already sample-aligned with the second.")
    iq.add_argument("second", type=Path, help="Second raw IQ file, with the same sample format.")
    iq.add_argument("--format", choices=FORMATS, required=True)
    iq.add_argument("--rate", type=positive_int, required=True)
    iq.add_argument("--method", choices=("energy", "average", "max"), default="energy")
    iq.add_argument("-o", "--output", type=Path, required=True, help="Output SigMF base path.")
    merge = commands.add_parser("supplement", help="Append new DF17 events from a diversity decode.")
    merge.set_defaults(run=supplement)
    merge.add_argument("first", type=Path, help="First channel's Beast file, preferred for duplicate timestamps.")
    merge.add_argument("second", type=Path, help="Second channel's Beast file, using the same sample time origin.")
    merge.add_argument("combined", type=Path, help="Beast file decoded from the diversity magnitude.")
    merge.add_argument("--confirm", type=Path, help="Require an exact payload match in this additional Beast file.")
    merge.add_argument("--window-ticks", type=positive_int, default=20, help="Matching tolerance at 12 MHz.")
    merge.add_argument("-o", "--output", type=Path, required=True, help="Output DF17 Beast file.")
    args = parser.parse_args()
    try:
        args.run(args)
    except (OSError, ValueError, ImportError) as error:
        print(f"iq-diversity: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

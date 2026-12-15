#!/usr/bin/env python3
"""Fit normalized IQ levels and carrier offsets for the MATLAB fleet generator."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core" / "scripts"))
from beast_frames import beast_frames

RATE = 2_400_000
TICKS = 12_000_000
SAMPLES_PER_CHIP = 1.2
PROBABILITIES = np.linspace(0, 1, 21)


def quantiles(values):
    return np.round(np.quantile(values, PROBABILITIES), 3).tolist()


def summary(values):
    return np.round(np.quantile(values, (0.1, 0.5, 0.9)), 3).tolist()


def noise_floor(iq):
    # Short windows on a fixed time grid. The median window is robust to
    # sparse transponder bursts. Remove each window's mean before measuring.
    offsets = np.arange(0, len(iq)-255, RATE // 200)
    samples = iq[offsets[:, None] + np.arange(256)] / 2048
    dc = np.median(samples.mean(axis=1), axis=0)
    power = np.median(np.var(samples, axis=1).sum(axis=1))
    return dc, power


def packet_levels(iq, packets, dc, noise):
    """Fit unit-height PPM apertures to the estimated on-pulse magnitudes."""
    estimates = np.full(len(packets), np.nan)
    window = np.arange(289)
    for begin in range(0, len(packets), 256):
        chunk = packets[begin:begin+256]
        arrival = np.array([r[0] for r in chunk]) / (TICKS / RATE)
        starts = np.floor(arrival).astype(int)
        valid = (starts >= 0) & (starts + window[-1] < len(iq))
        bits = np.unpackbits(np.frombuffer(b"".join(bytes.fromhex(r[1]) for r in chunk), dtype=np.uint8))
        chips = np.zeros((len(chunk), 240))
        chips[:, [0, 2, 7, 9]] = 1
        chips[np.arange(len(chunk))[:, None], 16 + 2*np.arange(112) + (1-bits.reshape(-1,112))] = 1
        integral = np.column_stack((np.zeros(len(chunk)), np.cumsum(chips, axis=1)))

        def aperture_edge(at):
            x = np.clip(at/SAMPLES_PER_CHIP, 0, 240)
            cell = np.minimum(x.astype(int), 239)
            rows = np.arange(len(chunk))[:, None]
            return integral[rows, cell] + (x-cell)*chips[rows, cell]

        centers = window + (starts-arrival)[:, None]
        weight = SAMPLES_PER_CHIP * (aperture_edge(centers+0.5) - aperture_edge(centers-0.5))
        weight[weight < 0.3] = 0
        raw = iq[np.clip(starts[:, None]+window, 0, len(iq)-1)]
        valid &= ~np.any((np.abs(raw.astype(np.int32)) >= 2028) & (weight[..., None] > 0), axis=(1,2))
        samples = raw/2048 - dc
        magnitude = np.sqrt(np.maximum(0, (samples*samples).sum(axis=2) - noise))
        gain = (weight*magnitude).sum(axis=1) / (weight*weight).sum(axis=1)
        valid &= gain > 0
        estimates[begin:begin+len(chunk)] = np.where(valid,20*np.log10(np.maximum(gain,1e-20)),np.nan)
    return estimates


def measure(raw, decoder, temp):
    iq = np.memmap(raw, mode="r", dtype="<i2").reshape(-1,2)
    if len(iq) < RATE:
        raise ValueError(f"{raw}: provide at least one second of 2.4 MS/s SC16Q11")
    stream = temp / "packets.beast"
    subprocess.run([str(decoder), str(raw), "--format", "sc16q11", "--rate", str(RATE),
                    "--weak-bits", "0", "--beast", str(stream)], check=True, capture_output=True)
    packets = [(ticks, payload) for ticks, payload, _ in beast_frames(stream.read_bytes())
               if len(payload) == 28 and int(payload[:2],16) >> 3 == 17]
    dc, noise = noise_floor(iq)
    levels = packet_levels(iq, packets, dc, noise)
    by_aircraft = defaultdict(list)
    by_payload = defaultdict(list)
    for (ticks, payload), level in zip(packets,levels):
        by_payload[payload].append((ticks,level))
        if np.isfinite(level):
            by_aircraft[payload[2:8]].append(level)
    medians = [np.median(v) for v in by_aircraft.values() if len(v) >= 3]
    if not medians or noise <= 0:
        raise ValueError(f"{raw}: no usable aircraft or noise measurements")
    report = dict(seconds=round(len(iq)/RATE,6), decoded_df17=len(packets),
                  usable_level_frames=int(np.isfinite(levels).sum()), aircraft=len(medians),
                  noise_dbfs=round(float(10*np.log10(noise)),3), level_dbfs_p10_p50_p90=summary(medians))
    return report, medians, by_payload


def paired_levels(left, right):
    # Fit the relative sample clock using unique exact payloads. Reject
    # distant copies of a recurring message before fitting the clock slope.
    anchors = sorted((a[0][0],right[p][0][0]-a[0][0]) for p,a in left.items()
                     if len(a)==1 and len(right.get(p,()))==1)
    if len(anchors) < 10:
        raise ValueError("fewer than ten unique, exact paired clock anchors")
    t, delta = np.array(anchors).T
    t = t / TICKS
    ordered = np.sort(delta)
    ends = np.searchsorted(ordered, ordered + 0.002*TICKS, side="right")
    low = np.argmax(ends - np.arange(len(ordered)))
    center = np.median(ordered[low:ends[low]])
    keep = np.abs(delta-center) < 0.002*TICKS
    slope, offset = np.polyfit(t[keep], delta[keep], 1)
    for gate_us in (150, 20):
        keep = np.abs(delta-(offset+slope*t)) <= gate_us*TICKS/1e6
        if np.count_nonzero(keep) < 10:
            raise ValueError("fewer than ten agreeing paired clock anchors")
        slope, offset = np.polyfit(t[keep], delta[keep], 1)

    tolerance = 10*TICKS/1e6
    matches = []
    for payload, a in left.items():
        b = right.get(payload, ())
        i = j = 0
        while i < len(a) and j < len(b):
            left_tick, left_db = a[i]
            right_tick, right_db = b[j]
            error = right_tick-left_tick-offset-slope*left_tick/TICKS
            if error < -tolerance:
                j += 1
            elif error > tolerance:
                i += 1
            else:
                if np.isfinite(left_db) and np.isfinite(right_db):
                    matches.append(left_db-right_db)
                i += 1
                j += 1
    if not matches:
        raise ValueError("no exact paired messages with usable IQ")
    return dict(matched_levels=len(matches), clock_anchors=int(np.count_nonzero(keep)),
                relative_clock_ppm=round(float(slope/TICKS*1e6),3),
                rx1_minus_rx2_db_p10_p50_p90=summary(matches))


def carrier_profile(path):
    with path.open(newline="") as file:
        fits = list(csv.DictReader(file))
    # Use the fit at entry into the capture, avoiding extrapolation to its
    # origin. Retain offset/drift together and drop short or unstable fits.
    rows = sorted((float(row["offset_first_hz"]),float(row["drift_hz_per_s"]))
                  for row in fits if float(row["span_s"]) >= 60
                  and float(row["drift_se_hz_per_s"]) <= 1
                  and abs(float(row["drift_hz_per_s"])) <= 20)
    if len(rows) < 10:
        raise ValueError("fewer than ten usable aircraft carrier fits")
    return np.round(rows,3).tolist()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decoder", type=Path, default=ROOT/"core/build/release/tools/adsb-demod")
    parser.add_argument("--aircraft-fit", type=Path, required=True, help="carrier-study --aircraft-out CSV")
    parser.add_argument("--carrier-source", default="local Doppler-corrected carrier fits")
    parser.add_argument("--pair", nargs=3, action="append", required=True, metavar=("LABEL","RX1","RX2"))
    parser.add_argument("--holdout", nargs=3, action="append", default=[], metavar=("LABEL","RX1","RX2"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    carrier = carrier_profile(args.aircraft_fit)
    training_levels = [[],[]]
    training_noise = [[],[]]
    reports = []
    with tempfile.TemporaryDirectory(prefix="adsb-capture-profile-") as stage:
        for split, pairs in (("fit",args.pair),("holdout",args.holdout)):
            for label, a, b in pairs:
                left, right = [measure(Path(raw),args.decoder,Path(stage)) for raw in (a,b)]
                report = dict(label=label, split=split, rx1=left[0], rx2=right[0],
                              paired=paired_levels(left[2],right[2]))
                print(json.dumps(report),flush=True)
                reports.append(report)
                if split == "fit":
                    for i, result in enumerate((left,right)):
                        training_levels[i].extend(result[1])
                        training_noise[i].append(result[0]["noise_dbfs"])

    profile = dict(version=1, sample_rate_hz=RATE, quantile_probability=PROBABILITIES.tolist(),
                   carrier_source=args.carrier_source,
                   carrier_offset_drift=carrier, windows=reports)
    for i, receiver in enumerate(("rx1","rx2")):
        profile[receiver] = dict(noise_dbfs=round(float(np.median(training_noise[i])),3),
                                 level_dbfs=quantiles(training_levels[i]))
    args.out.write_text(json.dumps(profile,indent=2,allow_nan=False)+"\n")


if __name__ == "__main__":
    main()

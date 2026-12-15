#!/usr/bin/env python3
"""Build deterministic paired ADS-B fixtures and score decoder events by time and payload."""

import argparse
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[2] / "core/scripts"
sys.path.insert(0, str(SCRIPTS))
from coherent_iq import WAVELENGTH, coherent, union

spec = importlib.util.spec_from_file_location("iq_score", SCRIPTS / "iq-score.py")
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)

RATE = 2_400_000
PHASE = 0.37
SPACING = WAVELENGTH * 0.45


def noise(rng, n, rms):
    return (rms / math.sqrt(2) * (rng.standard_normal(n, dtype=np.float32)
                                 + 1j * rng.standard_normal(n, dtype=np.float32))).astype("<c8")


def fixture(tools, directory, seed, case):
    rng = np.random.default_rng(seed + 1000)
    sources, truth = [], []
    directions = (-33, 13, 58) if seed == 79 else (-49, -8, 31)
    for i, angle in enumerate(directions if case != "noise" else ()):
        prefix = directory / f"source{i}"
        subprocess.run([str(tools / "adsb-iqsynth"), "-o", str(prefix), "--format", "cf32",
                        "--no-noise", "--ground-reflection", "0", "--min-snr", "-80",
                        "--aircraft", "22", "--ground", "0", "--max-range", "60", "--duration", "1.5",
                        "--tail", "0.01", "--seed", str(seed * 10 + i), "--threads", "2"],
                       check=True, stdout=subprocess.DEVNULL)
        data = np.fromfile(prefix.with_suffix(".sigmf-data"), dtype="<c8")
        info = json.loads(prefix.with_suffix(".sigmf-meta").read_text())
        active = abs(data)[abs(data) > 0]
        data *= np.float32(0.057 / np.quantile(active, 0.70))
        sources.append((data, angle))
        for row in info["annotations"]:
            if int(row["adsb:hex"][:2], 16) >> 3 == 17:
                truth.append(dict(row, angle=angle))
    n = len(sources[0][0]) if sources else RATE
    a = noise(rng, n, 0.024)
    b = np.zeros(n, dtype="<c8")
    cfo = 320.0 if case == "impaired" else 0.0
    delay = 7 if case == "impaired" else 0
    drift = 0.9e-6 if case == "impaired" else 0.0
    gain = 0.65 if case == "impaired" else 1.0
    rms_b = 0.032 if case == "impaired" else 0.024
    for data, angle in sources:
        a += data
        phase = PHASE + 2 * np.pi * SPACING / WAVELENGTH * math.sin(math.radians(angle))
        b += gain * np.exp(1j * phase) * data
        if case == "impaired":
            # A secondary path on RX2 with its own complex gain and delay.
            b[6:] += 0.27j * gain * np.exp(1j * phase) * data[:-6]
    if case == "impaired":
        raw_time = (np.arange(n) - delay) / (1 + drift)
        b *= np.exp(2j * np.pi * cfo / RATE * np.arange(n))
        b = np.interp(raw_time, np.arange(n), b, left=0, right=0).astype("<c8")
    b += noise(rng, n, rms_b)
    a.tofile(directory / "rx1.cf32")
    b.tofile(directory / "rx2.cf32")
    # Account for collisions between separately generated source scenes.
    truth = sorted(truth, key=lambda row: row["adsb:sample_pos"])
    mixed = sum(y["adsb:sample_pos"] - x["adsb:sample_pos"] < RATE * 120e-6
                for x, y in zip(truth, truth[1:]))
    return truth, mixed, delay, drift, cfo


def evaluate(truth, report):
    first = report["first_sample"]
    last = first + report["samples"]
    truth = [row for row in truth if first <= row["adsb:sample_pos"] < last]
    streams = report["streams"]
    streams["one_beam"] = union(streams["beam0"])
    streams["opposite_pair"] = union(streams["beam0"], streams["beam2"])
    matches = {}
    summary = {}
    for name, events in streams.items():
        pairs = []
        false, _ = score.score_by_time(truth, [(t, h) for t, h, _ in events], 12e6 / RATE,
                                      offset=0, matched_pairs=pairs)
        matches[name] = {id(row) for _, row in pairs}
        summary[name] = {"correct": len(pairs), "unmatched": len(false),
                         "recall": len(pairs) / len(truth) if truth else None}
    phase_events = {(row["tick"], row["payload"]): row for row in report["phase_measurements"]}
    pairs = []
    score.score_by_time(truth, [(t, h) for t, h, _ in streams["all"]], 12e6 / RATE,
                        offset=0, matched_pairs=pairs)
    errors = []
    for tick, row in pairs:
        observation = phase_events.get((tick, row["adsb:hex"]))
        if observation and len(observation.get("angles_deg", [])) == 1:
            errors.append(abs(observation["angles_deg"][0] - row["angle"]))
    ab, mag, coh = (matches[name] for name in ("ab", "magnitude", "coherent"))
    return {"truth": len(truth), "streams": summary,
            "coherent_only_vs_ab": len(coh - ab),
            "coherent_only_vs_ab_and_magnitude": len(coh - ab - mag),
            "magnitude_only_vs_ab_and_coherent": len(mag - ab - coh),
            "angle_count": len(errors), "angle_opportunities": len(pairs),
            "angle_median_error_deg": float(np.median(errors)) if errors else None,
            "angle_p95_error_deg": float(np.quantile(errors, 0.95)) if errors else None}


def snr_control():
    """Measure output noise with independent noise and an isolated phase reference."""
    rng = np.random.default_rng(140)
    a, b = (noise(rng, 200_000, 1.0) for _ in range(2))
    measured = {}
    for label, amplitude, ratio in (("equal_egc", 1.0, 1.0),
                                    ("unequal_egc", 0.4, 1.0),
                                    ("unequal_mrc", 0.4, 0.4)):
        reference = np.array([amplitude * np.exp(0.7j)])
        signal = coherent(np.ones(1), reference, 1, 1, 0.7, ratio)
        combined_noise = coherent(a, b, 1, 1, 0.7, ratio)
        measured[label] = float(10 * np.log10(abs(signal[0]) ** 2 * np.mean(abs(a) ** 2)
                                             / np.mean(abs(combined_noise) ** 2)))
    return measured


def decode_pair(tools, directory, name, calibration):
    subprocess.run([sys.executable, str(SCRIPTS / "coherent_iq.py"), str(directory / "rx1.cf32"),
                    str(directory / "rx2.cf32"), str(directory / name), "--demod",
                    str(tools / "adsb-demod"), "--format", "cf32", *calibration], check=True)
    return json.loads((directory / name / "report.json").read_text())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tools", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    args.output.mkdir()
    all_results = []
    for seed, case in ((31, "equal"), (79, "equal"), (113, "impaired"),
                       (117, "noise"), (119, "noise"), (127, "noise")):
        directory = args.output / f"{case}-{seed}"
        directory.mkdir()
        truth, overlaps, delay, drift, cfo = fixture(args.tools, directory, seed, case)
        # The equal cases use a shared clock and a separately supplied hardware phase.
        # The impaired case estimates clock/CFO blindly and makes no absolute AoA claim.
        calibration = (["--delay-samples", "0", "--frequency-hz", "0"] if case != "impaired" else [])
        if case == "equal":
            calibration += ["--spacing-m", str(SPACING), "--hardware-phase-rad", str(PHASE)]
        report = decode_pair(args.tools, directory, "result", calibration)
        result = dict(evaluate(truth, report), seed=seed, case=case, overlapping_df17_neighbors=overlaps,
                      expected_timing=[delay, drift * 1e6], expected_frequency_hz=cfo,
                      measured_timing=report["timing"], measured_frequency=report["frequency"],
                      runtime_seconds=report["runtime_seconds"])
        if case == "impaired":
            # Fit a receiver weight from observed high-coherence bursts in the
            # first half. Truth enters only the scoring on the second half.
            midpoint = report["first_sample"] + report["samples"] // 2
            tick_boundary = midpoint * 12e6 / RATE
            ratios = [row["whitened_amplitude_ratio"] for row in report["phase_measurements"]
                      if row["tick"] < tick_boundary and row["coherence"] >= 0.8]
            if not ratios:
                raise ValueError("no calibration bursts for weighted comparison")
            ratio = float(np.median(ratios))
            weighted = decode_pair(args.tools, directory, "weighted", ["--weight-ratio", str(ratio)])
            heldout = [row for row in truth if row["adsb:sample_pos"] >= midpoint]
            for model in (report, weighted):
                model["streams"] = {key: [frame for frame in events if frame[0] >= tick_boundary]
                                    for key, events in model["streams"].items()}
            result["weighted_holdout"] = {"fit_bursts": len(ratios), "ratio": ratio,
                                          "equal": evaluate(heldout, report),
                                          "weighted": evaluate(heldout, weighted)}
        all_results.append(result)
        print(json.dumps(result), flush=True)
    (args.output / "summary.json").write_text(json.dumps(all_results, indent=2) + "\n")
    (args.output / "snr-control.json").write_text(json.dumps(snr_control(), indent=2) + "\n")


if __name__ == "__main__":
    main()

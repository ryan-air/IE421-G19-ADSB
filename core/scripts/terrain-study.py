#!/usr/bin/env python3
"""Compare raster resolution and ridge placement on the same synthetic IQ traffic."""

import argparse
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys


GROUND_M = 230
WEST_DEG = -89.291
SOUTH_DEG = 39.027
EXTENT_DEG = 2.1
# Each east-west ridge is a triangular profile (latitude, half width, peak MSL).
NEAR = (40.173, 0.018, 900)
FAR = (40.331, 0.026, 1200)
FINE = 0.0015625


def elevation(lat, ridges):
    return max((GROUND_M + (peak - GROUND_M) * max(0.0, 1.0 - abs(lat - centre) / width)
                for centre, width, peak in ridges), default=GROUND_M)


def write_grid(path, ridges, cell, north_shift):
    count = math.ceil(EXTENT_DEG / cell)
    south = SOUTH_DEG + north_shift
    with path.open("w") as output:
        output.write(f"ncols {count}\nnrows {count}\nxllcorner {WEST_DEG}\nyllcorner {south:.10f}\ncellsize {cell}\n")
        for row in range(count):
            lat = south + (count - row - 0.5) * cell
            value = f"{elevation(lat, ridges):.3f}"
            output.write(" ".join([value] * count) + "\n")


def run_case(build, base, seed, ridges, cell, north_shift, manifest):
    grid = base.with_suffix(".asc")
    meta = base.with_suffix(".sigmf-meta")
    beast = base.with_suffix(".beast")
    write_grid(grid, ridges, cell, north_shift)
    with base.with_suffix(".log").open("w") as log:
        subprocess.run([build / "tools/adsb-iqsynth", "-o", base, "--terrain", grid,
                        "--aircraft", "75", "--duration", "2", "--tail", "1", "--max-range", "45",
                        "--seed", str(seed), "--threads", "1", "--ground", "0",
                        "--ground-reflection", "0", "--min-snr", "-100"],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
        subprocess.run([build / "tools/adsb-demod", meta, "--beast", beast],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    score = base.with_suffix(".score.json")
    with score.open("w") as output:
        subprocess.run([sys.executable, Path(__file__).with_name("iq-score.py"), meta, beast,
                        "--df", "17", "--clock-metrics", "--json"], stdout=output, check=True)

    capture = json.loads(meta.read_text())
    attrs = capture["global"]
    rows = {}
    losses = {}
    for row in capture["annotations"]:
        key = (row["adsb:icao"], row["adsb:tx_ns"], row["adsb:hex"])
        rows[key] = (row["adsb:sample_pos"], row["adsb:doppler_hz"])
        losses[key] = row["adsb:terrain_loss_db"]
        peak = elevation(row["adsb:lat"], (NEAR, FAR))
        if row["adsb:alt_ft"] * 0.3048 <= peak:
            raise ValueError(f"{base.name}: synthetic transmission {key} is at or below the terrain")
    expected = attrs["adsb:stats"]["transmissions"]
    if len(rows) != expected or attrs["adsb:terrain"]["direct_covered"] != expected or None in losses.values():
        raise ValueError(f"{base.name}: some transmissions are missing, duplicated or outside the grid")
    if manifest is not None and rows != manifest:
        raise ValueError(f"{base.name}: payloads, arrival times or Doppler differ from the flat control")

    scored = json.loads(score.read_text())
    matched, truth = scored["df"]["DF17"]
    return rows, losses, {
        "cell_deg": cell,
        "north_shift_deg": north_shift,
        "covered": expected,
        "attenuated": attrs["adsb:terrain"]["direct_attenuated"],
        "max_loss_db": max(losses.values()),
        "df17_matched": matched,
        "df17_truth": truth,
        "df17_unmatched": scored["false"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="build directory containing adsb-iqsynth and adsb-demod")
    parser.add_argument("--out", type=Path, required=True, help="new output directory for IQ and scores")
    parser.add_argument("--seed", type=int, default=421)
    args = parser.parse_args()
    args.out.mkdir(parents=True)

    cases = [
        ("flat", (), 0.025, 0.0),
        ("near", (NEAR,), FINE, 0.0),
        ("far", (FAR,), FINE, 0.0),
        ("both-coarse", (NEAR, FAR), 0.025, 0.0),
        ("both-coarse-shifted", (NEAR, FAR), 0.025, 0.0125),
        ("both-medium", (NEAR, FAR), 0.0125, 0.0),
        ("both-fine", (NEAR, FAR), 0.00625, 0.0),
        ("both-finer", (NEAR, FAR), 0.003125, 0.0),
        ("both-reference", (NEAR, FAR), FINE, 0.0),
    ]
    manifest = None
    results, losses = {}, {}
    for name, ridges, cell, shift in cases:
        manifest, losses[name], results[name] = run_case(args.build.resolve(), args.out / name,
                                                        args.seed, ridges, cell, shift, manifest)

    reference = losses["both-reference"]
    for name in results:
        if not name.startswith("both-"):
            continue
        delta = sorted(abs(losses[name][key] - loss) for key, loss in reference.items())
        results[name]["mean_abs_delta_db"] = statistics.fmean(delta)
        results[name]["p99_abs_delta_db"] = delta[math.ceil(0.99 * len(delta)) - 1]
        results[name]["max_abs_delta_db"] = delta[-1]
    both_hit = sum(losses["near"][key] > 0.0 and losses["far"][key] > 0.0 for key in reference)
    second_increases = sum(loss - losses["near"][key] > 0.001 for key, loss in reference.items())
    max_over_stronger = max(abs(loss - max(losses["near"][key], losses["far"][key]))
                            for key, loss in reference.items())
    summary = {"seed": args.seed, "scenarios": results, "both_ridges_attenuate": both_hit,
               "adding_far_increases_loss": second_increases,
               "max_difference_from_stronger_ridge_db": max_over_stronger}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"{'Scenario':22} {'Covered':>7} {'Loss > 0':>8} {'p99 |Δ| dB':>10} {'DF17 match':>11} {'Unmatched':>9}")
    for name, result in results.items():
        matched = f"{result['df17_matched']}/{result['df17_truth']}"
        delta = f"{result['p99_abs_delta_db']:.2f}" if name.startswith("both-") else "-"
        print(f"{name:22} {result['covered']:7} {result['attenuated']:8} "
              f"{delta:>10} {matched:>11} {result['df17_unmatched']:9}")
    print(f"{both_hit} paths attenuated in both single-ridge runs, "
          f"{second_increases} with more loss after adding the far ridge")
    print(f"Largest difference from the stronger single-ridge loss: {max_over_stronger:.3f} dB")


if __name__ == "__main__":
    main()

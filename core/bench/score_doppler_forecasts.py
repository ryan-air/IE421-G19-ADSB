"""Paired raw-carrier and causal Doppler residual forecasts on clean adsb-carrier CSV."""
import argparse
import csv
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from score_carrier_forecasts import quality_burst


def percentile95(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1]


def collect(path):
    bursts = defaultdict(list)
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["df"] == "17":
                bursts[row["icao"]].append(row)

    groups = defaultdict(list)
    per_address = defaultdict(list)
    counts = Counter()
    inside = [0, 0]
    for address, rows in bursts.items():
        source = None
        previous_time = None
        last_update = None
        for row in sorted(rows, key=lambda r: float(r["time_s"])):
            t = float(row["time_s"])
            if previous_time == t:
                continue
            previous_time = t
            # Read the earlier track first. Publish this row's geometry only for later bursts.
            geometric_hz = None
            if source and t - source[0] <= 10 and t - source[1] <= 3:
                geometric_hz = source[2]
            if row["range_rate_mps"] and 0 <= float(row["pos_age_s"]) <= 10:
                fix_time = t - float(row["pos_age_s"])
                radial = float(row["range_rate_mps"])
                source = (fix_time, t, -1.09e9 * radial / 299792458)
            if not quality_burst(row):
                continue
            counts["quality"] += 1
            if geometric_hz is None:
                continue
            counts["geometry"] += 1
            f = float(row["freq_hz"])
            measurements = [f, f - geometric_hz]
            if last_update is None or t - last_update > 3:
                means = measurements.copy()
                estimates = measurements.copy()
                variance = 300.0**2
                history_size = 1
            else:
                gap = t - last_update
                variance += 100.0**2 * gap
                if history_size >= 5:
                    # Order: mean raw, mean corrected, KF raw, KF corrected.
                    errors = tuple(abs(z - estimate) for estimators in (means, estimates)
                                   for z, estimate in zip(measurements, estimators))
                    width = 1.96 * math.sqrt(variance + 300.0**2)
                    for i in range(2):
                        inside[i] += errors[2+i] <= width
                    strength = "snr_below_20" if float(row["snr_db"]) < 20 else "snr_at_least_20"
                    gap_group = "gap_below_0.5s" if gap < .5 else "gap_at_least_0.5s"
                    for label in ("all", strength, gap_group):
                        groups[label].append(errors)
                    per_address[address].append(errors)
                history_size += 1
                gain = variance / (variance + 300.0**2)
                for i, z in enumerate(measurements):
                    means[i] += (z - means[i]) / history_size
                    estimates[i] += gain * (z - estimates[i])
                variance *= 1 - gain
            last_update = t
    return counts, groups, per_address, inside


def report(path):
    counts, groups, per_address, inside = collect(path)
    print(f"# quality={counts['quality']} prior_geometry={counts['geometry']} aircraft_scored={len(per_address)}")
    print("subset,forecasts,mean_raw_p95_hz,mean_doppler_p95_hz,kf_raw_p95_hz,kf_doppler_p95_hz")
    for label, values in groups.items():
        print(f"{label},{len(values)}," + ",".join(f"{percentile95(col):.2f}" for col in zip(*values)))
    if per_address:
        by_aircraft = [[percentile95(col) for col in zip(*values)] for values in per_address.values()]
        print("# median within-aircraft p95 (Hz): " +
              ",".join(f"{median(col):.2f}" for col in zip(*by_aircraft)))
        for name, i in (("mean", 0), ("KF", 2)):
            differences = [row[i + 1] - row[i] for row in by_aircraft]
            print(f"# {name} corrected minus raw within-aircraft p95: median={median(differences):.2f} Hz, "
                  f"improved={sum(d < 0 for d in differences)}/{len(differences)}")
        print("# KF raw,corrected measurement interval coverage: " +
              ",".join(f"{k/len(groups['all']):.4f}" for k in inside))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    report(parser.parse_args().clip)

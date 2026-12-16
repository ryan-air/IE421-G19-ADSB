"""Compare next-burst carrier forecasts on clean adsb-carrier CSVs, one clip at a time."""

import argparse
import csv
import math
from collections import defaultdict, deque
from pathlib import Path
from statistics import median


def quality_burst(row):
    return (row["df"] == "17" and int(row["clipped"]) == 0
            and float(row["coherence"]) >= 0.9 and float(row["sigma_hz"]) <= 300)


def load_observations(path):
    observations = defaultdict(list)
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            if quality_burst(row):
                observations[row["icao"]].append((float(row["time_s"]), float(row["freq_hz"])))

    return observations


def score(path):
    observations = load_observations(path)
    errors = defaultdict(list)
    scored_aircraft = set()
    inside = 0
    for address, bursts in observations.items():
        previous_time = None
        history = deque(maxlen=5)
        for time, frequency in sorted(bursts):
            if time == previous_time:
                continue
            if previous_time is None or time - previous_time > 3:
                history.clear()
                estimate = frequency
                running_mean = frequency
                observations_in_run = 1
                variance = 300.0 ** 2
            else:
                variance += 100.0 ** 2 * (time - previous_time)
                measurement_variance = 300.0 ** 2
                if len(history) == history.maxlen:
                    scored_aircraft.add(address)
                    errors["last"].append(abs(frequency - history[-1]))
                    errors["median5"].append(abs(frequency - median(history)))
                    errors["mean"].append(abs(frequency - running_mean))
                    errors["kalman"].append(abs(frequency - estimate))
                    inside += abs(frequency - estimate) <= 1.96 * math.sqrt(variance + measurement_variance)
                observations_in_run += 1
                running_mean += (frequency - running_mean) / observations_in_run
                gain = variance / (variance + measurement_variance)
                estimate += gain * (frequency - estimate)
                variance *= 1 - gain
            history.append(frequency)
            previous_time = time

    count = len(errors["kalman"])
    if count == 0:
        return f"{path.name}: no eligible forecasts"
    p95 = {name: sorted(values)[math.ceil(0.95 * count) - 1] for name, values in errors.items()}
    return (f"{path.name}: {len(scored_aircraft)} aircraft, {count} forecasts, "
            f"p95 absolute error (Hz) last={p95['last']:.1f} median5={p95['median5']:.1f} "
            f"mean={p95['mean']:.1f} kalman={p95['kalman']:.1f}, "
            f"interval coverage={inside}/{count} ({100*inside/count:.1f}%)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", type=Path, nargs="+")
    for clip in parser.parse_args().clips:
        print(score(clip))

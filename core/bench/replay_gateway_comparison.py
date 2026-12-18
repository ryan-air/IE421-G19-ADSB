"""Compare the gateway and frozen turn-aware models on archived six-second forecasts."""
import argparse
from bisect import bisect_left
from collections import defaultdict
import csv
import hashlib
from io import TextIOWrapper
import json
import math
from pathlib import Path
import subprocess
from zipfile import ZipFile

import numpy as np

from maneuver_forecast_study import model_configs
from replay_maneuver_forecasts import METERS_PER_DEGREE, NS, forecast_windows, predict, prepare


MODELS = ["gateway_window", "gateway_trail", "study_cv", "three_mode", "five_mode"]
NODE_RUNNER = Path(__file__).with_name("replay_gateway_cones.mjs")


def read_position_trails(stream):
    by_address = defaultdict(dict)
    for line in stream:
        row = json.loads(line)
        position = row.get("pos")
        type_code = row.get("tc", -1)
        if (row.get("df") == 17 and row.get("st") == "ok" and not row.get("ground")
                and position and position[2] == "global" and "alt" in row
                and (9 <= type_code <= 18 or 20 <= type_code <= 22)):
            key = (round(row["t"] * NS), *position[:2])
            by_address[row["icao"]][key] = row["alt"]
    return {
        address: [(time, {"timestamp": time // 1_000_000, "lat": lat, "lon": lon, "altitude": altitude})
                  for (time, lat, lon), altitude in sorted(fixes.items())]
        for address, fixes in by_address.items()
    }


def evaluate(clip, position_trails, windows):
    cases = []
    queries = []
    timestamps = {address: [time for time, _ in trail] for address, trail in position_trails.items()}
    for window, address, cutoff, history, ref in windows:
        prepared = prepare(history, cutoff, ref)
        if prepared is None:
            continue
        start = prepared[0]
        trail = position_trails.get(address, [])
        times = timestamps.get(address, [])
        right = bisect_left(times, cutoff)
        left = bisect_left(times, start)
        if right - left < 2:
            continue
        recent = [point for _, point in trail[left:right]]
        full = [point for _, point in trail[max(0, right - 200):right]]
        cases.append({"trails": [recent, full], "cutoffMs": cutoff / 1e6, "targetMs": ref[0] / 1e6})
        origin = next(value for t, kind, value in history if t == start and kind == "pos")
        queries.append((window, address, prepared, origin, ref[2]))

    output = subprocess.run(["node", NODE_RUNNER], input=json.dumps(cases),
                            text=True, capture_output=True, check=True).stdout
    configs = [*model_configs(.002), model_configs(.002, True)[1]]
    for (window, address, prepared, origin, reference), positions in zip(
            queries, json.loads(output), strict=True):
        gateway = [
            METERS_PER_DEGREE * math.hypot(
                lat - reference[0],
                math.remainder(lon - reference[1], 360) * math.cos(math.radians(origin[0])),
            ) for lat, lon in positions
        ]
        scores = [*gateway, *(float(predict(config, prepared)[0]) for config in configs)]
        yield [clip, window, address, prepared[-1], *scores]


def archived_cases(archive):
    expected = archive.with_suffix(".sha256").read_text().split()[0]
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError(f"Archive checksum mismatch: {archive}")
    with ZipFile(archive) as bundle:
        for name in sorted(bundle.namelist()):
            if name.startswith("observations/") and name.endswith(".jsonl"):
                with TextIOWrapper(bundle.open(name), encoding="utf-8") as source:
                    trails = read_position_trails(source)
                with TextIOWrapper(bundle.open(name), encoding="utf-8") as source:
                    yield from evaluate(Path(name).stem, trails, forecast_windows(source))


def percentile_groups(records):
    groups = defaultdict(list)
    for row in records:
        clip, _, _, group, *errors = row
        session = clip.split("T")[0]
        for scope, name in [("clip", clip), ("session", session), ("pooled", "all")]:
            groups[scope, name, "all"].append(errors)
            groups[scope, name, group].append(errors)
    for (scope, name, group), rows in sorted(groups.items()):
        for model, errors in zip(MODELS, zip(*rows), strict=True):
            yield [scope, name, group, len(rows), model,
                   round(float(np.median(errors)), 2), round(float(np.percentile(errors, 95)), 2)]


def write_table(path, header, rows):
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the result tables")
    parser.add_argument("archives", type=Path, nargs="+")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output directory")
    records = [row for archive in args.archives for row in archived_cases(archive)]
    args.output.mkdir()
    write_table(args.output / "forecasts.csv", ["clip", "window", "icao", "group", *MODELS], records)
    write_table(args.output / "summary.csv",
                ["scope", "name", "group", "forecasts", "model", "median_m", "p95_m"],
                percentile_groups(records))

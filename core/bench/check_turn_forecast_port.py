"""Verify the gateway port on synthetic or preserved six-second research forecasts."""
import argparse
import csv
from io import TextIOWrapper
import json
import math
from pathlib import Path
import subprocess
from zipfile import ZipFile

import numpy as np

from maneuver_forecast_study import DT, SIGMAS, make_tracks, model_configs
from replay_maneuver_forecasts import NS, forecast_windows, predict, prepare


def cases(archive):
    with ZipFile(archive) as bundle:
        for name in sorted(bundle.namelist()):
            if not name.startswith("observations/") or not name.endswith(".jsonl"):
                continue
            with TextIOWrapper(bundle.open(name), encoding="utf-8") as source:
                for window, address, cutoff, ref_history, ref in forecast_windows(source):
                    item = prepare(ref_history, cutoff, ref)
                    if item is None:
                        continue
                    start, observations, query, target, _ = item
                    yield (Path(name).stem, str(window), address), item, {
                        "start": start,
                        "observations": [[t, axes.start, value.tolist()] for t, axes, value in observations],
                        "query": query,
                        "target": target.tolist(),
                    }


def synthetic_cases():
    rng = np.random.default_rng(42142)
    rates = np.tile([0, -1, 1, -2, 2, -3, 3], 8)
    truth = make_tracks(rng, rates)
    measurements = truth + rng.normal(size=truth.shape) * SIGMAS
    step_ns = round(DT * NS)
    for track in range(len(rates)):
        origin = measurements[0, track, :2]
        observations = []
        for tick in range(1, 63):
            time = tick * step_ns
            if tick % 2:
                observations.append((time, slice(2, 4), measurements[tick, track, 2:]))
            else:
                observations.append((time, slice(0, 2), measurements[tick, track, :2] - origin))
        query = 74 * step_ns
        target = truth[74, track, :2] - origin
        prepared = 0, observations, query, target, None
        yield track, prepared, {
            "start": 0,
            "observations": [[t, axes.start, value.tolist()] for t, axes, value in observations],
            "query": query,
            "target": target.tolist(),
        }


def node_predictions(examples):
    runner = """
import { readFileSync } from 'node:fs';
import { fitTurnFilter, forecastTurnFilter } from './gateway/src/turn_forecast.mjs';
const results = JSON.parse(readFileSync(0, 'utf8')).map((c) => {
  const { center, covariance } = forecastTurnFilter(fitTurnFilter(c.start, c.observations), c.query);
  const [x, y] = center.map((v, i) => c.target[i] - v);
  const [[a, b], [c21, d]] = covariance;
  const det = a * d - b * c21;
  return [Math.hypot(x, y), (d*x*x - (b+c21)*x*y + a*y*y) / det <= 5.991465,
    Math.sqrt(5.991465) * det ** .25];
});
process.stdout.write(JSON.stringify(results));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", runner],
                            input=json.dumps([c for _, _, c in examples]), text=True,
                            capture_output=True, check=True)
    return json.loads(result.stdout)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path, nargs="?")
    parser.add_argument("archives", type=Path, nargs="*")
    args = parser.parse_args()
    if bool(args.reference) != bool(args.archives):
        parser.error("Supply a reference CSV and at least one observation archive together")
    if args.reference:
        with args.reference.open() as source:
            expected = {(r["clip"], r["window"], r["icao"]): float(r["three_mode"]) for r in csv.DictReader(source)}
        examples = [case for archive in args.archives for case in cases(archive)]
        assert len(examples) == len(expected)
    else:
        expected = None
        examples = list(synthetic_cases())
    worst = 0.
    covariance_checks = 0
    cfg = model_configs(.002)[1]
    for index, ((key, prepared, _), values) in enumerate(zip(examples, node_predictions(examples), strict=True)):
        if expected is None or index % 8 == 0:
            error, covered, radius = predict(cfg, prepared)
            assert values[1] == covered and math.isclose(values[2], radius, abs_tol=1e-6), key
            covariance_checks += 1
        previous = float(error) if expected is None else expected.pop(key)
        worst = max(worst, abs(values[0] - previous))
    assert not expected and worst < 1e-6, worst
    print(f"{len(examples)} center errors match within {worst:.3g} m, {covariance_checks} covariance checks passed")

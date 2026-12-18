"""Score frozen filters against clean, withheld ADS-B global position reports."""
import argparse
from collections import defaultdict
import csv
from functools import lru_cache
import json
import math
from pathlib import Path
import sys

import numpy as np

from maneuver_forecast_study import model_configs, observe, process_noise, step, transitions

NS = 1_000_000_000
TICK = NS // 2
METERS_PER_DEGREE = 60 * 1852


@lru_cache(maxsize=256)
def propagation(rates, elapsed_ns):
    dt = elapsed_ns / NS
    return transitions(rates, dt), process_noise(dt)


def advance(bank, rates, switching, start, end):
    # One mode interaction per half-second. Split propagation at actual message times.
    identity = np.eye(len(rates))
    while start < end:
        boundary = min(end, (start // TICK + 1) * TICK)
        dynamics, noise = propagation(rates, boundary - start)
        matrix = switching if start % TICK == 0 else identity
        bank = step(bank, dynamics, matrix, noise)
        start = boundary
    return bank


def windows(path):
    with path.open() as stream:
        yield from forecast_windows(stream)


def forecast_windows(stream):
    events = defaultdict(list)
    last_tick = 0
    for line in stream:
        row = json.loads(line)
        t = round(row["t"] * NS)
        last_tick = max(last_tick, t)
        if row.get("df") != 17 or row.get("st") != "ok" or row.get("ground"):
            continue
        pos = row.get("pos")
        tc = row.get("tc", -1)
        if pos and pos[2] == "global" and (9 <= tc <= 18 or 20 <= tc <= 22):
            item = (t, "pos", tuple(pos[:2]))
        elif tc == 19 and row.get("sub") in (1, 2) and "gs" in row and "trk" in row:
            speed = row["gs"] * 1852 / 3600
            track = math.radians(row["trk"])
            item = (t, "vel", (speed * math.sin(track), speed * math.cos(track)))
        else:
            continue
        events[t // (32 * NS), row["icao"]].append(item)
    for (window, address), rows in sorted(events.items()):
        if (window + 1) * 32 * NS > last_tick:
            continue
        cutoff = (32 * window + 20) * NS
        rows = sorted(set(rows))
        refs = [r for r in rows if r[1] == "pos" and abs(r[0] - cutoff - 6 * NS) <= NS // 4]
        if refs:
            ref = min(refs, key=lambda r: abs(r[0] - cutoff - 6 * NS))
            yield window, address, cutoff, [r for r in rows if r[0] < cutoff], ref


def prepare(history, cutoff, ref):
    positions = [r for r in history if r[1] == "pos"]
    if not positions or ref[0] - positions[-1][0] > 10 * NS:
        return None
    start = positions[0]
    for before, after in zip(positions, positions[1:]):
        if after[0] - before[0] > 10 * NS:
            start = after
    rows = [r for r in history if r[0] >= start[0] and r != start]
    if sum(r[1] == "pos" for r in rows) < 1 or sum(r[1] == "vel" for r in rows) < 2:
        return None
    lat, lon = start[2]

    def local(coords):
        east = math.remainder(coords[1] - lon, 360) * math.cos(math.radians(lat))
        return np.array([east, coords[0] - lat]) * METERS_PER_DEGREE

    observations = [(t, slice(0, 2), local(value)) if kind == "pos"
                    else (t, slice(2, 4), np.array(value)) for t, kind, value in rows]
    recent = [(t, v) for t, kind, v in rows if kind == "vel" and t >= cutoff - 6 * NS]
    group = "unknown"
    if len(recent) >= 2:
        (a, v), (b, w) = recent[0], recent[-1]
        if b - a >= 3 * NS and min(math.hypot(*v), math.hypot(*w)) >= 35:
            angle = math.degrees(math.remainder(math.atan2(*v) - math.atan2(*w), 2 * math.pi))
            group = "higher" if abs(angle) * NS / (b - a) >= .8 else "lower"
    return start[0], observations, ref[0], local(ref[2]), group


def predict(config, prepared):
    _, mode_rates, switching, prior = config
    rates = tuple(mode_rates)
    now, observations, query, target, _ = prepared
    bank = (np.zeros((1, len(rates), 4)), np.tile(np.diag([144, 144, 10000, 10000]), (1, len(rates), 1, 1)),
            np.array([prior]))
    for t, axes, measurement in observations:
        bank = advance(bank, rates, switching, now, t)
        bank = observe(bank, measurement[None, :], axes)
        now = t
    states, covs, weights = advance(bank, rates, switching, now, query)
    positions = states[0, :, :2]
    w = weights[0]
    center = w @ positions
    delta = positions - center
    covariance = np.einsum("m,mij->ij", w, covs[0, :, :2, :2]) + (w[:, None] * delta).T @ delta
    err = target - center
    return (np.linalg.norm(err), float(err @ np.linalg.solve(covariance, err)) <= 5.991465,
            math.sqrt(5.991465) * np.linalg.det(covariance)**.25)


def evaluate(path):
    groups = defaultdict(list)
    candidates = 0
    addresses = set()
    configs = [model_configs(.002)[0], model_configs(.002)[1], model_configs(.002, True)[1]]
    for _, address, cutoff, history, ref in windows(path):
        candidates += 1
        prepared = prepare(history, cutoff, ref)
        if prepared is None:
            continue
        addresses.add(address)
        scores = [predict(cfg, prepared) for cfg in configs]
        groups["all"].append(scores)
        groups[prepared[-1]].append(scores)
    for group, rows in groups.items():
        for name, scores in zip(("CV", "three", "five"), zip(*rows)):
            errors, covered, radii = zip(*scores)
            yield (path.stem, group, candidates, len(addresses), len(rows), name,
                   round(np.percentile(errors, 95), 2), round(np.mean(covered), 4), round(np.median(radii), 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", type=Path, nargs="+")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow("clip,group,clip_reference_queries,clip_aircraft_scored,forecasts,model,p95_m,coverage95,median_radius_m".split(","))
    for path in parser.parse_args().clips:
        writer.writerows(evaluate(path))

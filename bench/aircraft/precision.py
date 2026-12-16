"""Address-balanced repeatability estimates for parked v1 tracks."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from random import Random
from statistics import median

from feed import events
from parked import intervals, offset


def interval_metrics(samples):
    """Per-category median radius and early-to-late displacement in metres."""
    groups = defaultdict(list)
    for stamp, position, category in samples:
        groups[category].append((stamp, position))
    for category, rows in groups.items():
        if len(rows) < 10:
            continue
        start, end = rows[0][0], rows[-1][0]
        width = (end-start)/4
        points = [p for _, p in rows]
        center = tuple(map(median, zip(*points)))
        radius = median(math.hypot(*offset(center, p)) for p in points)
        early = [p for t, p in rows if t <= start+width]
        late = [p for t, p in rows if t >= end-width]
        drift = None
        if end-start >= 300_000_000_000 and min(len(early), len(late)) >= 3:
            a, b = (tuple(map(median, zip(*group))) for group in (early, late))
            drift = math.hypot(*offset(a, b))
        yield category, radius, drift


def estimate(groups):
    """An address has one vote regardless of messages or visits."""
    values = [median(v) for v in groups.values()]
    result = dict(addresses=len(values), intervals=sum(map(len, groups.values())))
    if values:
        result['median_m'] = median(values)
    if len(values) >= 10:
        rng = Random(421)
        draws = sorted(median(rng.choices(values, k=len(values))) for _ in range(5000))
        result['bootstrap95_m'] = [draws[124], draws[4874]]
    return result


def summarize(runs):
    radii = defaultdict(lambda: defaultdict(list))
    shifts = defaultdict(lambda: defaultdict(list))
    pairs = defaultdict(list)
    total = 0
    for address, samples in runs:
        total += 1
        current = {}
        for category, radius, drift in interval_metrics(samples):
            current[category] = radius
            radii[category][address].append(radius)
            if drift is not None:
                shifts[category][address].append(drift)
        if 9 in current and 10 in current:
            pairs[address].append(current[10]-current[9])
    return dict(total_intervals=total, categories={
        q: dict(radius=estimate(rows), displacement=estimate(shifts[q]))
        for q, rows in sorted(radii.items())}, paired_10_minus_9=estimate(pairs))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stream', type=Path)
    parser.add_argument('--zero-uncapped', action='store_true',
                        help='require reported zero speed and omit the 10 m radius cut')
    args = parser.parse_args()
    selection = dict(speed_dkt=0, radius_m=math.inf) if args.zero_uncapped else {}
    result = summarize(intervals(events(args.stream), with_address=True, **selection))
    result['zero_uncapped'] = args.zero_uncapped
    print(json.dumps(result, indent=2))
    if not result['categories']:
        raise SystemExit('No qualifying categories')

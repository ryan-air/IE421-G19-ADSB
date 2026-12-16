"""Compare parked-selection effects on the same surface stream."""
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

from feed import events
from parked import intervals, offset, scatter


def paired(runs):
    """Within-run comparisons reduce confounding from different parking sites."""
    pairs = defaultdict(list)
    count = 0
    for run in runs:
        count += 1
        center = tuple(median(axis) for axis in zip(*(pt for _, pt, _ in run)))
        radii = defaultdict(list)
        for _, pt, category in run:
            radii[category].append(math.hypot(*offset(center, pt)))
        for lo in sorted(radii):
            for hi in sorted(radii):
                if hi > lo and min(len(radii[lo]), len(radii[hi])) >= 10:
                    pairs[f'{lo}-{hi}'].append(median(radii[hi])-median(radii[lo]))
    return dict(intervals=count, contrasts={
        key: dict(intervals=len(values), higher_tighter=sum(x < 0 for x in values),
                  ties=values.count(0), median_delta_m=median(values))
        for key, values in pairs.items()})


def compare(path, reference):
    report = {}
    for name, options in [('baseline', {}), ('no_radius', dict(radius_m=math.inf)),
                          ('zero_uncapped', dict(speed_dkt=0, radius_m=math.inf)),
                          ('zero_speed', dict(speed_dkt=0)), ('ten_minutes', dict(duration_s=600))]:
        _, summary = scatter(events(path), **options)
        if name == 'baseline' and json.loads(json.dumps(summary)) != reference:
            raise ValueError('surface cache did not reproduce full feed baseline')
        report[name] = dict(categories=summary, **paired(intervals(events(path), **options)))
    return report


if __name__ == '__main__':
    print(json.dumps(compare(sys.argv[1], json.loads(Path(sys.argv[2]).read_text())), indent=2))

"""Aggregate repeated parked intervals by transmitting address."""
from collections import defaultdict
import json
import random
from statistics import median
import sys

from feed import events
from parked import intervals
from sensitivity import paired


def summarize(runs):
    groups = defaultdict(list)
    for address, run in runs:
        contrast = paired([run])['contrasts'].get('9-10')
        if contrast:
            groups[address].append(contrast['median_delta_m'])
    values = [median(group) for group in groups.values()]
    if not values:
        return dict(addresses=0, intervals=0)
    result = dict(addresses=len(values), intervals=sum(map(len, groups.values())),
                  tighter=sum(v < 0 for v in values), ties=values.count(0), median_m=median(values))
    if len(values) >= 10:
        rng = random.Random(421)
        draws = sorted(median(rng.choices(values, k=len(values))) for _ in range(10000))
        result['bootstrap95_m'] = [draws[249], draws[9749]]
    return result


if __name__ == '__main__':
    print(json.dumps({name: summarize(intervals(events(sys.argv[1]), with_address=True, **opts))
                      for name, opts in [('baseline', {}), ('zero_uncapped', dict(
                          speed_dkt=0, radius_m=float('inf')))]}, indent=2))

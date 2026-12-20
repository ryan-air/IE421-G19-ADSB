"""Separate parked interval selection from within-run position weighting."""
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median
import sys

from feed import events
from parked import intervals
from precision import interval_metrics
from refresh_compare import replay_feed
from refresh_precision import sampled


def radius(samples):
    return {q:r for q,r,_ in interval_metrics(samples)}


def compare(before, after, refresh):
    owners = {}
    for i,(addr,run) in enumerate(before):
        for t,_,_ in run:
            if (addr,t) in owners:
                raise ValueError('nonunique change')
            owners[addr,t] = i
    used = Counter()
    groups = Counter()
    shifts = defaultdict(lambda: defaultdict(list))
    for addr,run in after:
        changes = [s for s in run if (addr,s[0]) not in refresh]
        overlap = {owners[addr,t] for t,_,_ in changes if (addr,t) in owners}
        used.update(overlap)
        groups['new' if not overlap else 'single' if len(overlap)==1 else 'merged'] += 1
        if not changes:
            groups['constant_runs'] += 1
        all_r, change_r = radius(run),radius(changes)
        for q in all_r.keys() & change_r.keys():
            shifts[q][addr].append(all_r[q]-change_r[q])
    return dict(before=len(before),after=len(after),lost=len(before)-len(used),
                split=sum(n>1 for n in used.values()),overlap=groups,
                within={q:dict(addresses=len(a),pairs=sum(map(len,a.values())),
                               delta_m=median(median(v) for v in a.values()))
                        for q,a in shifts.items()})


def study(tools, path):
    refresh = set()
    def observe(source):
        for row in source:
            if row.get('update_mask',0)&4096:
                refresh.add((row['icao'],row['event_ts_ns']))
            yield row
    with replay_feed(tools,path,path.stem[-1]) as dst:
        before = list(intervals(events(dst,True),with_address=True))
        after = list(intervals(sampled(observe(events(dst,True))),with_address=True))
    return compare(before,after,refresh)


if __name__=='__main__':
    print(json.dumps({p.stem:study(Path(sys.argv[1]),p) for p in map(Path,sys.argv[2:])},
                     indent=2,allow_nan=False))

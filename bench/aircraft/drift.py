"""Equal-interval robust dispersion, with tails retained and reported."""
from collections import defaultdict
import json
import math
from statistics import median
import sys

from feed import events
from parked import intervals, offset


def center(points):
    return tuple(median(axis) for axis in zip(*points))


def measure(run):
    origin = center([p for _,p,_ in run])
    points = [offset(origin,p) for _,p,_ in run]
    first,last = run[0][0],run[-1][0]
    quarter = (last-first)/4
    early = [p for p,(t,_,_) in zip(points,run) if t<=first+quarter]
    late = [p for p,(t,_,_) in zip(points,run) if t>=last-quarter]
    drift = math.dist(center(early),center(late))
    by_quality = defaultdict(list)
    for point,(_,_,q) in zip(points,run):
        by_quality[q].append(math.hypot(*point))
    for q,values in by_quality.items():
        if len(values)<10:
            continue
        mid = median(values)
        mad = median(abs(x-mid) for x in values)
        threshold = mid+3*1.4826*mad
        yield q,mid,sorted(values)[math.ceil(.95*len(values))-1],drift,(
            sum(x>threshold for x in values) if mad else None),len(values)


def aggregate(runs):
    groups = defaultdict(list)
    count = 0
    for run in runs:
        count += 1
        for q,*row in measure(run):
            groups[q].append(row)
    result = {}
    for q,rows in groups.items():
        mid,p95,drift,tails,n = zip(*rows)
        result[q] = dict(intervals=len(rows),median_radius=median(mid),
                         median_p95=median(p95),median_run_drift=median(drift),
                         zero_mad=tails.count(None),flagged=sum(x or 0 for x in tails),
                         scored=sum(size for x,size in zip(tails,n) if x is not None))
    return dict(runs=count, categories=result)


if __name__=='__main__':
    print(json.dumps(aggregate(intervals(events(sys.argv[1]))),indent=2))

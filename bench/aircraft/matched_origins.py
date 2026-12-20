"""Receiver sensitivity on common forecast origins in synchronized short sessions."""
from bisect import bisect_left
from collections import defaultdict
import json
import math
import sys

from paired_turns import counts
from score_outage import contrast, detect
from session_transfer import read


def index(rows, tolerance):
    groups = defaultdict(list)
    for r in rows:
        if not math.isfinite(r['now']):
            raise ValueError('nonfinite time')
        groups[r['icao']].append(r)
    for group in groups.values():
        group.sort(key=lambda r: r['now'])
        if any(b['now']-a['now'] <= 2*tolerance for a,b in zip(group,group[1:])):
            raise ValueError('potentially ambiguous cadence')
    return groups


def align(left, right, tolerance):
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError('invalid tolerance')
    a, b = index(left,tolerance), index(right,tolerance)
    for key in sorted(a.keys() & b.keys()):
        times = [r['now'] for r in b[key]]
        for x in a[key]:
            j = bisect_left(times,x['now']-tolerance)
            if j < len(times) and times[j] <= x['now']+tolerance:
                yield x,b[key][j]


def forecast(rows, h):
    delta = [r['gaps'][h][3]-r['gaps'][h][2] for r in rows]
    if not all(map(math.isfinite,delta)):
        raise ValueError('invalid forecast error')
    return contrast(delta,[r['icao'] for r in rows])


def study(left, right, tolerance):
    matched = list(align(left,right,tolerance))
    pairs = [(x,y) for x,y in matched if x['group']==y['group']]
    labels = [(x,y) for x,y in pairs if 'turn' in x and 'turn' in y]
    def alerts(r):
        return counts(r)[:,1]-int(r['turn'])
    result = dict(origins=[len(left),len(right)], aligned=len(matched), same_group=len(pairs),
                  addresses=len({x['icao'] for x,y in pairs}), labeled=len(labels),
                  label_disagreement=sum(x['turn']!=y['turn'] for x,y in labels),
                  alert_disagreement=[sum(int(alerts(x)[i]!=alerts(y)[i]) for x,y in labels)
                                      for i in range(3)],
                  detection=[detect(list(side)) for side in zip(*labels)], horizons={})
    for h in sorted({k for r in left+right for k in r['gaps']},key=int):
        common = [(x,y) for x,y in pairs if h in x['gaps'] and h in y['gaps']]
        result['horizons'][h] = dict(
            eligible=[sum(h in r['gaps'] for r in side) for side in (left,right)],
            common=len(common), turn_minus_gateway_m=[forecast(side,h) for side in zip(*common)])
    return result


if __name__ == '__main__':
    a,b = (list(read(p)) for p in sys.argv[1:])
    if not a or not b:
        raise ValueError('empty session')
    print(json.dumps({ms:study(a,b,ms) for ms in (0.005,1000)}, indent=2, allow_nan=False))

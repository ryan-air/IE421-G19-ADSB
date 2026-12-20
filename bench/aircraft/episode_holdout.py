"""Stream the later half of the fifth November day without saving dense output."""
from collections import Counter
from itertools import groupby
import json
import sys

from maneuver_episodes import evaluate
from session_transfer import DAY5, HALF


def summarize(rows):
    seen = set()
    addresses = set()
    result = {}
    for key, group in groupby(rows, key=lambda r:r['id']):
        if key in seen:
            raise ValueError('non-contiguous segment')
        seen.add(key)
        hold = [r for r in group if DAY5+HALF+60000<=r['now']<DAY5+2*HALF-18000]
        if not hold:
            continue
        addresses.update(r['icao'] for r in hold if r.get('turn'))
        for gap in (3000,1000):
            d = evaluate(hold,gap)
            totals = result.setdefault(gap,dict(origins=0,labeled=0,episodes=0,rules={}))
            for k in ('origins','labeled','episodes'):
                totals[k] += d.get(k,0)
            for k,v in d['rules'].items():
                totals['rules'].setdefault(k,Counter()).update(v)
    if not result:
        raise ValueError('no holdout data')
    return dict(positive_addresses=len(addresses),by_gap=result)


if __name__ == '__main__':
    print(json.dumps(summarize(map(json.loads,sys.stdin)),indent=2))

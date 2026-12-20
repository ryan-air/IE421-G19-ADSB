"""Paired timing evidence at the first observed positive proxy window."""
from collections import Counter
from itertools import groupby
import json
import sys

from maneuver_episodes import flags
from session_transfer import read, DAY5, HALF
from score_outage import contrast


def starts(rows):
    previous = None
    for r in rows:
        if previous and (previous['now']>=r['now'] or previous['icao']!=r['icao']):
            raise ValueError('invalid flight sequence')
        if r.get('turn') is True:
            if not previous or r['now']-previous['now']>3000 or 'turn' not in previous:
                yield r,None
            elif not previous['turn']:
                yield r,previous
        previous = r


def analyze(rows, later=False):
    seen = set()
    support = Counter()
    scores = [Counter() for _ in range(3)]
    ids, delta = [], []
    for key, segment in groupby(rows,key=lambda r:r['id']):
        if key in seen:
            raise ValueError('noncontiguous flight')
        seen.add(key)
        if later:
            segment = (r for r in segment if DAY5+HALF+60000<=r['now']<DAY5+2*HALF-18000)
        for row, prior in starts(segment):
            support['total'] += 1
            if prior is None:
                support['left_censored'] += 1
                continue
            current, past = flags(row), flags(prior)
            for i, rule in enumerate(scores):
                rule['active'] += int(current[i])
                rule['already_active'] += int(current[i] and past[i])
            ids.append(row['icao'])
            delta.append(int(current[2])-int(current[1]))
    return dict(support=support, rules=scores, added_at_start=contrast(delta,ids) if ids else None)


if __name__ == '__main__':
    if sys.argv[1:] == ['--later']:
        result = analyze(map(json.loads,sys.stdin),True)
    else:
        result = [analyze(read(p)) for p in sys.argv[1:]]
    print(json.dumps(result,indent=2,allow_nan=False))

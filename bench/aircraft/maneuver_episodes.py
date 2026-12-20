"""Count runs of positive future-turn proxies and rising alert edges."""
from collections import Counter, defaultdict
import json
import sys

from session_transfer import read


def flags(row):
    pos = row['posRate']
    rate = pos if row['direct'] is None else row['direct']
    velocity = rate is not None and abs(rate)>=1
    return (pos is not None and abs(pos)>=1, velocity, velocity or row['intent'] is True)


def evaluate(rows, gap=3000):
    flights = defaultdict(list)
    for r in rows:
        flights[r['id']].append(r)
    stats = [Counter() for _ in range(3)]
    positives = set()
    total = Counter()
    for segment in flights.values():
        prev = None
        active = False
        seen = [False]*3
        for r in sorted(segment,key=lambda x:x['now']):
            if prev and (r['now']<=prev['now'] or r['icao']!=prev['icao']):
                raise ValueError('duplicate time or mixed segment')
            adjacent = prev is not None and r['now']-prev['now']<=gap
            start = not adjacent or not active
            active = r.get('turn') is True
            total['origins'] += 1
            total['labeled'] += 'turn' in r
            if active and start:
                total['episodes'] += 1
                positives.add(r['icao'])
                seen = [False]*3
            prior = flags(prev) if adjacent else (False,)*3
            for i,alert in enumerate(flags(r)):
                if alert and not prior[i]:
                    status = 'unknown' if 'turn' not in r else 'positive' if active else 'negative'
                    stats[i][status+'_onsets'] += 1
                if active and alert and not seen[i]:
                    stats[i]['covered'] += 1
                    seen[i] = True
            prev = r
    return dict(**total,positive_addresses=len(positives),
                rules=dict(zip(('position','velocity','combined'),stats)))


if __name__ == '__main__':
    print(json.dumps([{gap:evaluate(read(path),gap) for gap in (3000,1000)}
                      for path in sys.argv[1:]],indent=2))

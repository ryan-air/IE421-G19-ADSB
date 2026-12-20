"""Paired sensitivity of a fixed turn pilot to aircraft mix and time."""
import gzip
import json
import sys
from collections import defaultdict

import numpy as np

from score_outage import contrast


def counts(row):
    position = row['posRate'] is not None and abs(row['posRate']) >= 1
    velocity = position if row['direct'] is None else abs(row['direct']) >= 1
    alerts = [position, velocity, velocity or row['intent'] is True]
    return np.array([[int(a and row['turn']), int(a) + int(row['turn'])] for a in alerts])


def scores(totals):
    den = totals[..., 1]
    return np.divide(2 * totals[..., 0], den, out=np.full(den.shape, np.nan), where=den > 0)


def detection(rows):
    grouped = defaultdict(lambda: np.zeros((3, 2), dtype=np.int64))
    for r in rows:
        if 'turn' in r:
            grouped[r['icao']] += counts(r)
    result = dict(origins=len(rows), labeled=sum('turn' in r for r in rows), addresses=len(grouped))
    if not grouped:
        return result
    data = np.stack(list(grouped.values()))
    point = scores(data.sum(axis=0))
    result['f1'] = [float(v) if np.isfinite(v) else None for v in point]
    if len(data) >= 10:
        rng = np.random.default_rng(421)
        draws = np.stack([scores(data[rng.integers(len(data), size=len(data))].sum(axis=0))
                          for _ in range(1000)])
        for name, change in zip(('velocity_gain', 'intent_gain'), np.diff(draws).T):
            valid = np.isfinite(change)
            result[name] = dict(undefined=int((~valid).sum()))
            if valid.all():
                result[name]['ci95'] = np.quantile(change, [.025, .975]).tolist()
    return result


def evaluate(rows, start_ms):
    bins = [[] for _ in range(6)]
    seen = set()
    active = defaultdict(list)
    for r in rows:
        key = r['id'], r['now']
        i = int((r['now'] - start_ms) // 14400000)
        if not 0 <= i < 6 or key in seen:
            raise ValueError('duplicate or outside evaluation day')
        seen.add(key)
        bins[i].append(r)
        rate = r['posRate'] if r['direct'] is None else r['direct']
        if 1 <= abs(rate) <= 6:
            for h, (_, velocity, gateway, turn, _) in r['gaps'].items():
                active[h].append((r['icao'], turn - velocity, turn - gateway))
    if not seen:
        raise ValueError('no origins')
    result = {}
    for h, samples in active.items():
        ids, dv, dg = zip(*samples)
        if not np.isfinite([dv, dg]).all():
            raise ValueError('invalid error')
        result[h] = dict(n=len(ids), vs_velocity=contrast(np.array(dv), ids),
                         vs_gateway=contrast(np.array(dg), ids))
    return dict(all=detection(rows), four_hour=[detection(b) for b in bins], active=result)


if __name__ == '__main__':
    with gzip.open(sys.argv[1], 'rt') as src:
        print(json.dumps(evaluate([json.loads(line) for line in src], int(sys.argv[2])),
                         allow_nan=False, indent=2))

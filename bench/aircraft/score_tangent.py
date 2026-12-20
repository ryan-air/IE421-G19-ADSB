"""Matched forecast comparisons against a frozen outage run."""
from collections import defaultdict
import gzip
import json
import sys

import numpy as np

from score_outage import contrast


def score(original, candidate):
    strata = defaultdict(list)
    seen = set()
    for line, enhanced in zip(original, candidate, strict=True):
        row = json.loads(enhanced)
        tangent = row.pop('tangent')
        key = (row['id'], row['now'])
        if key in seen or row != json.loads(line) or tangent.keys() != row['gaps'].keys():
            raise ValueError('unpaired origins or forecast targets')
        seen.add(key)
        rate = row['direct'] if row['direct'] is not None else row['posRate']
        for h, (_, cv, gateway, turn, _) in row['gaps'].items():
            data = (row['icao'], cv, gateway, turn, tangent[h])
            strata['all', h].append(data)
            strata[row['group'], h].append(data)
            if rate is not None and 1 <= abs(rate) <= 6:
                strata['direct' if row['direct'] is not None else 'geometric', h].append(data)
            elif turn != tangent[h]:
                raise ValueError('changed outside turn gate')
    if not strata:
        raise ValueError('no targets')
    result = defaultdict(dict)
    for (group, h), rows in sorted(strata.items()):
        addresses, *errors = zip(*rows)
        x = np.asarray(errors, dtype=float)
        if not np.isfinite(x).all() or (x < 0).any():
            raise ValueError('invalid distance')
        result[group][h] = dict(n=len(rows), mean=x.mean(axis=1).tolist(),
                                p95=np.percentile(x, 95, axis=1).tolist(),
                                paired=contrast(x[3]-x[2], addresses))
    return dict(origins=len(seen), groups=result)


if __name__ == '__main__':
    with gzip.open(sys.argv[1], 'rt') as a, gzip.open(sys.argv[2], 'rt') as b:
        print(json.dumps(score(a, b), indent=2, allow_nan=False))

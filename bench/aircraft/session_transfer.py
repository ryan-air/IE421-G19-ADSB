"""Apply frozen day-five calibration to separate short receiver sessions."""
import gzip
import json
import sys
from collections import Counter
from itertools import chain

from outage_radii import report
from score_outage import contrast, score

DAY5 = 760344576
HALF = 43200000


def read(path):
    with gzip.open(path, 'rt') as src:
        yield from map(json.loads, src)


def calibration(rows):
    for r in rows:
        elapsed = r['now'] - DAY5
        if not 0 <= elapsed < 2*HALF:
            raise ValueError('unexpected calibration clock')
        if elapsed < HALF:
            yield dict(r, now=elapsed)


def holdout(rows):
    # Map session-relative origins into report's test partition only.
    # Neither errors nor feature histories use this synthetic clock.
    for r in rows:
        if not 0 <= r['now'] < HALF:
            raise ValueError('expected short session starting near zero')
        yield dict(r, now=r['now']+HALF)


def study(train, rows):
    if not rows:
        raise ValueError('no evaluation origins')
    if {r['id'] for r in train} & {r['id'] for r in rows}:
        raise ValueError('shared flight identifier')
    overlap = {r['icao'] for r in train} & {r['icao'] for r in rows}
    result = score(rows)
    result['calibration_address_overlap_before_folding'] = len(overlap)
    result['origins_by_group'] = Counter(r['group'] for r in rows)
    result['transfer'] = report(chain(train, holdout(rows)), 0)
    for h, entry in result['transfer'].items():
        targets = [r for r in rows if h in r['gaps']]
        if len(targets) != entry['strata']['all']['gateway_raw']['n']:
            raise ValueError('target lost')
        entry['unavailable'] = len(rows)-len(targets)
        entry['tangent_minus_turn'] = contrast(
            [r['tangent'][h]-r['gaps'][h][3] for r in targets],
            [r['icao'] for r in targets])
    return result


if __name__ == '__main__':
    fit = list(calibration(read(sys.argv[1])))
    print(json.dumps([study(fit, list(read(path))) for path in sys.argv[2:]],
                     allow_nan=False, indent=2))

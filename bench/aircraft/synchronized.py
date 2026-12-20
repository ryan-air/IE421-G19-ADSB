"""Common forecast origins before checking labels or outcomes."""
import json
import sys

from matched_origins import index, study
from session_transfer import read

TOLERANCE_MS = 0.005
SPACING_MS = 10000


def paired(left, right, delay_ms=0):
    if not 0 <= delay_ms < SPACING_MS:
        raise ValueError("invalid first-pair delay")
    a, b = index(left, TOLERANCE_MS), index(right, TOLERANCE_MS)
    for address in sorted(a.keys() & b.keys()):
        j = 0
        x_next = y_next = None
        for x in a[address]:
            t = x['now']
            while j < len(b[address]) and b[address][j]['now'] < t-TOLERANCE_MS:
                j += 1
            if j == len(b[address]):
                break
            y = b[address][j]
            if y["now"] > t+TOLERANCE_MS:
                continue
            if x_next is None:
                x_next, y_next = t+delay_ms, y["now"]+delay_ms
            if t < x_next or y["now"] < y_next:
                continue
            yield x, y
            x_next, y_next = t+SPACING_MS, y['now']+SPACING_MS
            j += 1


def compare(left, right):
    pairs = list(paired(left, right))
    if not pairs:
        raise ValueError('no common timestamps')
    results = study([x for x,y in pairs], [y for x,y in pairs], TOLERANCE_MS)
    results['dense_origins'] = [len(left), len(right)]
    if results['aligned'] != len(pairs):
        raise ValueError('lost pairs')
    return results


if __name__ == '__main__':
    print(json.dumps(compare(*[list(read(p)) for p in sys.argv[1:]]),
                     allow_nan=False, indent=2))

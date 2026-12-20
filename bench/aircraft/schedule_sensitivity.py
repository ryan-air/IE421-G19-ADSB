"""Timing sensitivity, never pooled as independent trials."""
import json
import sys

from matched_origins import study
from session_transfer import read
from synchronized import paired, TOLERANCE_MS


def sweep(left, right):
    for delay in range(0,10000,1000):
        rows = list(paired(left,right,delay))
        if not rows:
            yield dict(delay_ms=delay, pairs=0)
            continue
        x,y = zip(*rows)
        result = study(list(x),list(y),TOLERANCE_MS)
        yield dict(delay_ms=delay,pairs=len(rows),labeled=result['labeled'],
                   discordant=result['label_disagreement'],alerts=result['alert_disagreement'],
                   detection=result['detection'],minute=result['horizons'].get('60'))


if __name__ == '__main__':
    print(json.dumps(list(sweep(*[list(read(p)) for p in sys.argv[1:]])),
                     allow_nan=False,indent=2))

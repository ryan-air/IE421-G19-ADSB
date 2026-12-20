"""Score observed future turn proxies and controlled position outages."""
from collections import defaultdict
import gzip
import json
import sys

import numpy as np


def contrast(values, addresses):
    """Mean of per-address differences with a paired cluster bootstrap."""
    _, index = np.unique(addresses, return_inverse=True)
    means = np.bincount(index, weights=values) / np.bincount(index)
    result = dict(n=len(means), delta=float(means.mean()))
    if len(means) >= 10:
        rng = np.random.default_rng(421)
        draws = rng.choice(means, size=(1000, len(means))).mean(axis=1)
        result['ci95'] = np.percentile(draws, [2.5, 97.5]).tolist()
    return result


def detect(rows):
    labeled = [r for r in rows if 'turn' in r]
    result = dict(missing_rate=sum(r['posRate'] is None for r in labeled), labeled=len(labeled), all=len(rows),
                  direct=sum(r['direct'] is not None for r in labeled),
                  intent=sum(r['intent'] is not None for r in labeled))
    for name in ['position', 'velocity', 'combined']:
        tp = fp = fn = 0
        for r in labeled:
            rate = r['posRate'] if name == 'position' or r['direct'] is None else r['direct']
            alert = (rate is not None and abs(rate) >= 1) or (name == 'combined' and r['intent'] is True)
            tp += int(alert and r['turn'])
            fp += int(alert and not r['turn'])
            fn += int(not alert and r['turn'])
        result[name] = dict(tp=tp, fp=fp, fn=fn,
                            precision=tp/(tp+fp) if tp+fp else None,
                            recall=tp/(tp+fn) if tp+fn else None,
                            f1=2*tp/(2*tp+fp+fn) if tp+fp+fn else None,
                            false_windows_per_sampled_hour=360*fp/len(labeled) if labeled else None)
    return result


def score(rows):
    gaps = defaultdict(list)
    for r in rows:
        for h, vals in r['gaps'].items():
            gaps[h].append((r['icao'], vals))
    result = dict(segments=len({r['id'] for r in rows}), aircraft=len({r['icao'] for r in rows}),
                  detection=detect(rows), gaps={})
    for h, entries in gaps.items():
        addresses, values = zip(*entries)
        x = np.asarray(values)
        if not np.isfinite(x).all() or np.any(x < 0):
            raise ValueError('invalid distance')
        result['gaps'][h] = dict(n=len(entries), mean=x[:, :4].mean(axis=0).tolist(),
                                 median=np.median(x[:, :4], axis=0).tolist(),
                                 p95=np.percentile(x[:, :4], 95, axis=0).tolist(),
                                 coverage95=float(np.mean(x[:, 2] <= x[:, 4])),
                                 turn_minus_kalman=contrast(x[:, 3]-x[:, 2], addresses),
                                 turn_minus_coast=contrast(x[:, 3]-x[:, 1], addresses))
    return result


if __name__ == '__main__':
    with gzip.open(sys.argv[1], 'rt') as src:
        data = [json.loads(line) for line in src]
    if not data:
        raise ValueError('no forecast origins')
    report = {'all': score(data)}
    for group in sorted({r['group'] for r in data}):
        report[group] = score([r for r in data if r['group'] == group])
    print(json.dumps(report, indent=2, allow_nan=False))

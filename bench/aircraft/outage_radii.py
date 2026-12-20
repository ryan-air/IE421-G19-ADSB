"""Chronological cross-fitted radial sensitivity on previously explored day five."""
from collections import defaultdict
import gzip
import json
import math
import sys

import numpy as np

from score_outage import contrast


def radius(rows):
    n = len(rows)
    k = math.ceil((n+1)*.95)
    if k > n:
        raise ValueError('insufficient calibration data')
    return np.partition(np.array([r[3] for r in rows]), k-1, axis=0)[k-1]


def summarize(data):
    x = np.asarray(data)
    if not len(x):
        return dict(n=0)
    residual = x[:,0]-x[:,1]
    return dict(n=len(x), coverage=float(np.mean(residual<=0)),
                radius_m=float(np.mean(x[:,1])),
                loss_m=float(np.mean(np.maximum(.95*residual,-.05*residual))))


def evaluate(cal, test):
    if not test or any(set(r[i] for r in cal).intersection(r[i] for r in test) for i in (0,1)):
        raise ValueError('empty test or shared flight/address')
    pooled = radius(cal)
    bands = {}
    for active in (False, True):
        rows = [r for r in cal if r[2] == active]
        if len(rows)>=100 and len({r[0] for r in rows})>=10:
            bands[active] = radius(rows)
    for _, _, active, errors, raw, _ in test:
        metrics = {'gateway_raw': (errors[0], raw)}
        for j, name in enumerate(('gateway','turn','tangent')):
            metrics[name+'_pooled'] = (errors[j], pooled[j])
            metrics[name+'_conditional'] = (errors[j], bands.get(active, pooled)[j])
        yield active, active not in bands, metrics


def sensitivity(active):
    if not active:
        return {}
    addresses, blocks, raw, conditional = zip(*active)
    raw = np.asarray(raw, dtype=float)
    conditional = np.asarray(conditional, dtype=float)
    result = dict(raw=contrast(raw, addresses),
                  conditional=contrast(conditional, addresses),
                  difference=contrast(conditional-raw, addresses), blocks=[])
    for i in range(3):
        mask = np.asarray(blocks)==i
        result['blocks'].append(dict(n=int(mask.sum()),
                                     raw=float(raw[mask].mean()) if mask.any() else None,
                                     conditional=float(conditional[mask].mean()) if mask.any() else None))
    return result


def cost(pairs):
    raw, conditional = zip(*pairs)
    error, before = np.asarray(raw).T
    other, after = np.asarray(conditional).T
    if not np.array_equal(error, other):
        raise ValueError('different point forecasts')
    covered = error <= before
    revised = error <= after
    return dict(raw=summarize(raw), conditional=summarize(conditional),
                gained=int(np.sum(~covered & revised)),
                lost=int(np.sum(covered & ~revised)),
                volume_ratio=float(np.sum(after**3)/np.sum(before**3))
                if before.any() else None)


def concentration(rows):
    counts = defaultdict(lambda: [0, 0])
    for address, (error, radius_m) in rows:
        counts[address][0] += 1
        counts[address][1] += int(error <= radius_m)
    n = len(rows)
    hits = sum(k for _, k in counts.values())
    drop = [(hits-k)/(n-m) for m,k in counts.values() if m<n]
    return dict(addresses=len(counts),
                equal_address=float(np.mean([k/m for m,k in counts.values()])),
                leave_one_out=[min(drop),max(drop)] if drop else None)


def report(rows, start):
    groups = defaultdict(lambda: [[],[]])
    seen = set()
    labels = {}
    for r in rows:
        key = r['id'], r['now']
        t = (r['now']-start)/1000
        if key in seen or not 0 <= t < 86400 or r['gaps'].keys()!=r['tangent'].keys():
            raise ValueError('invalid origin')
        seen.add(key)
        label = r.get('group', 'unknown')
        if labels.setdefault(r['id'], label) != label:
            raise ValueError('inconsistent flight label')
        rate = r['direct'] if r['direct'] is not None else r['posRate']
        active = rate is not None and 1 <= abs(rate) <= 6
        for h, (_, _, gateway, turn, raw) in r['gaps'].items():
            # Bracketing can use an endpoint up to three seconds later.
            if t+int(h)+3 >= (43200 if t < 43200 else 86400):
                continue
            errors = [gateway,turn,r['tangent'][h]]
            if not all(math.isfinite(v) and v>=0 for v in errors+[raw]):
                raise ValueError('invalid distance')
            sample = (r['icao'], r['id'], active, errors, raw, int((t-43200)//14400))
            groups[h][int(t>=43200)].append(sample)
    if not groups:
        raise ValueError('no eligible targets')
    result = {}
    for h, (cal, test) in groups.items():
        bins = defaultdict(lambda: defaultdict(list))
        fallback = 0
        clusters = defaultdict(list)
        signals = []
        paired = defaultdict(list)
        for fold in range(4):
            fit = [r for r in cal if int(r[0],16)%4 != fold]
            hold = [r for r in test if int(r[0],16)%4 == fold]
            if not hold:
                continue
            for sample, (active, used_pool, metrics) in zip(hold, evaluate(fit,hold), strict=True):
                if active:
                    err, raw = metrics['gateway_raw']
                    signals.append((sample[0], sample[5], err<=raw,
                                    err<=metrics['gateway_conditional'][1]))
                comparison = metrics['gateway_raw'], metrics['gateway_conditional']
                paired['all'].append(comparison)
                regime = 'active' if active else 'other'
                paired[regime].append(comparison)
                label = labels[sample[1]]+'/'+regime
                paired[label].append(comparison)
                clusters[label].append((sample[0], comparison[1]))
                fallback += used_pool
                for name, pair in metrics.items():
                    bins['all'][name].append(pair)
                    bins['active' if active else 'other'][name].append(pair)
        if not test or len(bins['all']['gateway_raw'])!=len(test):
            raise ValueError('incomplete holdout')
        result[h] = dict(concentration={k:concentration(v) for k,v in clusters.items()},
                         costs={k:cost(v) for k,v in paired.items()},
                         active_sensitivity=sensitivity(signals), calibration_pool=len(cal), fallback=fallback,
                         strata={k:{m:summarize(v) for m,v in g.items()} for k,g in bins.items()})
    return result


if __name__ == '__main__':
    with gzip.open(sys.argv[1], 'rt') as src:
        print(json.dumps(report(map(json.loads, src), int(sys.argv[2])), indent=2))

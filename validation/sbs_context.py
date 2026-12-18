"""Classify additional fixes by nearby empty SBS messages without changing scoring."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
import json
import math
from statistics import median
from pathlib import Path
import sys

from position_audit import Reports, load_sbs_positions
from compare_positions import MATCH_DEG


def interval(stamps, t, radius):
    return bisect_left(stamps, t-radius), bisect_right(stamps, t+radius)


def classify(stamps, empty, t, radius):
    begin, end = interval(empty, t, radius)
    if begin == end:
        return 'none'
    if end != begin + 1:
        return 'multiple_empty'
    lo, hi = interval(stamps, empty[begin], radius)
    if hi != lo + 1 or stamps[lo] != t:
        return 'competing_frames'
    return 'unique_empty'


def bracket_error(rows, times, t, x, y, radius):
    """Horizontal offset in metres from two-sided, same-type linear interpolation."""
    before, after = bisect_left(times, t)-1, bisect_right(times, t)
    if before < 0 or after == len(rows):
        return None
    t0, t1 = times[before], times[after]
    if t-t0 > radius or t1-t > radius:
        return None
    fraction = (t-t0)/(t1-t0)
    a, b = rows[before], rows[after]
    dx = x - (a[1] + fraction * (b[1]-a[1]))
    dy = y - (a[2] + fraction * (b[2]-a[2]))
    return 111195 * math.hypot(dx, dy * math.cos(math.radians(x)))


def context(extra, inputs, empty, by_type):
    # Only the Chicago prefix, away from the poles and antimeridian.
    times = {}
    for key, rows in by_type.items():
        rows.sort(key=lambda r: r[0])
        times[key] = [r[0] for r in rows]
    absent = Counter()
    near = Counter()
    samples = defaultdict(list)
    totals = Counter()
    for key, t, tc, x, y, source in extra:
        stamps = times.get(key, [])
        if tc <= 18 and classify(inputs[key], empty[key], t, 100_000_000) == 'none':
            start, end = interval(stamps, t, 100_000_000)
            if end != start:
                absent['near_populated'] += 1
                candidates = by_type[key][start:end]
                same = any(abs(row[1]-x) < MATCH_DEG and abs(row[2]-y) < MATCH_DEG
                           for row in candidates)
                a, b = interval(inputs[key], t, 200_000_000)
                near[('same' if same else 'different') +
                     ('_competing' if b-a > 1 else '_isolated')] += 1
            elif not stamps:
                absent['no_same_type_positions'] += 1
            elif t < stamps[0]:
                absent['before_first'] += 1
            elif t > stamps[-1]:
                absent['after_last'] += 1
            else:
                absent['within_span'] += 1
        name = ('surface' if key[1] == '2' else 'airborne') + '_' + source
        totals[name] += 1
        error = bracket_error(by_type[key], stamps, t, x, y, 10**10)
        if error is not None:
            samples[name].append(error)
    groups = {}
    for name, count in totals.items():
        values = sorted(samples[name])
        groups[name] = dict(total=count, bracketed=len(values),
                            median_m=median(values) if values else None,
                            p95_m=values[math.ceil(.95*len(values))-1] if values else None)
    return dict(no_blank_100ms=absent, populated_100ms=near, bracket_10s=groups)


def reverse_match(accepted, by_type, *, causal=False, latest_first=False):
    other, lags = [], []
    for key, fixes in accepted.items():
        stamps = [item[1] for item in fixes]
        if causal and stamps != sorted(stamps):
            raise ValueError('causal matching requires ordered fixes')
        pool = None if causal else Reports((t, x, y, key[1]) for _, t, _, x, y, _ in fixes)
        used = set()
        reports = by_type.get(key, [])
        for stamp, lat, lon, _ in (reversed(reports) if latest_first else reports):
            if causal:
                lo = bisect_left(stamps, stamp-10**9)
                hi = bisect_right(stamps, stamp)
                idx = next((i for i in range(hi-1, lo-1, -1) if i not in used
                            and abs(fixes[i][3]-lat) < MATCH_DEG
                            and abs(fixes[i][4]-lon) < MATCH_DEG), None)
            else:
                idx = pool.pop_index(stamp, lat, lon, 10**9)
            if idx is not None:
                used.add(idx)
                lags.append(stamp-fixes[idx][1])
        other.extend(item for i, item in enumerate(fixes) if i not in used)
    return other, lags


def lag_stats(lags):
    absolute = sorted(abs(t) for t in lags)
    return dict(matches=len(lags), negative=sum(t < 0 for t in lags),
                above_100ms=sum(t > 100_000_000 for t in absolute),
                mean_absolute_ms=sum(absolute)/len(lags)/1e6 if lags else None,
                p95_absolute_ms=absolute[math.ceil(.95*len(lags))-1]/1e6 if lags else None)


def observations(folder):
    meta = json.loads((folder/'feed.json').read_text())
    if meta['speed'] != 1 or meta['sent'] != meta['records']:
        raise ValueError('expected fully sent 1x comparison')
    rows = folder/'sbs.csv'
    by_type, empty, inputs = (defaultdict(list) for _ in range(3))
    for addr, positions in load_sbs_positions(rows, meta).items():
        for row in positions:
            by_type[addr, row[3]].append(row)
    accepted = defaultdict(list)
    original_lags = []
    pools = {key: Reports(values) for key, values in by_type.items()}
    with rows.open() as stream:
        for line in stream:
            p = line.rstrip().split(',')
            if len(p) < 19 or p[1] != 'MSG' or p[2] not in ('2','3') or p[15] or p[16]:
                continue
            empty[p[5].upper().lstrip('~'), p[2]].append(
                meta['first_rx_ns'] + int(p[0]) - meta['t0_wall_ns'])
    extra = []
    with (folder/'frames.jsonl').open() as stream:
        for line in stream:
            if '"tc"' not in line:
                continue
            m = json.loads(line, parse_float=Decimal)
            tc = m['tc']
            if not (5 <= tc <= 18 or 20 <= tc <= 22):
                continue
            key = m['icao'].upper(), '2' if tc <= 8 else '3'
            t = int(m['t']*10**9)
            if tc <= 18:
                inputs[key].append(t)
            if 'pos' not in m:
                continue
            x, y = (round(v*10**7)/1e7 for v in m['pos'][:2])
            pool = pools.get(key)
            index = pool.pop_index(t, x, y, 10**9) if pool else None
            item = (key, t, tc, x, y, m["pos"][2])
            accepted[key].append(item)
            if index is None:
                extra.append(item)
            else:
                original_lags.append(by_type[key][index][0]-t)
    for collection in (inputs, empty):
        for times in collection.values():
            times.sort()
    if not pools or not inputs:
        raise ValueError('no comparison data')
    return by_type, empty, inputs, accepted, pools, extra, original_lags


def audit(folder):
    by_type, empty, inputs, accepted, pools, extra, original_lags = observations(folder)
    result = dict(extra=len(extra), remaining_sbs=sum(len(p.live) for p in pools.values()),
                  type_codes=Counter(row[2] for row in extra))
    for ms in (100, 250, 500):
        result[f'context_{ms}ms'] = Counter(
            'outside_sbs_types' if tc > 18 else classify(inputs[k], empty[k], t, ms*10**6)
            for k, t, tc, *_ in extra)
    # Run the same greedy rule with SBS rows as the queries, so early
    # accepted fixes cannot consume future reports before those are scored.
    result['original_lag'] = lag_stats(original_lags)
    for order in ('sbs_first', 'sbs_causal', 'latest_causal'):
        other, lags = reverse_match(accepted, by_type, causal=order != 'sbs_first',
                                     latest_first=order == 'latest_causal')
        counts = Counter('outside_sbs_types' if tc > 18 else classify(
            inputs[k], empty[k], t, 100_000_000) for k, t, tc, *_ in other)
        result[order] = dict(extra=len(other), lag=lag_stats(lags),
                             remaining_sbs=sum(map(len, by_type.values()))-len(lags),
                             context_100ms=counts)
    result.update(context(extra, inputs, empty, by_type))
    return result


if __name__ == '__main__':
    print(json.dumps(audit(Path(sys.argv[1])), indent=2))

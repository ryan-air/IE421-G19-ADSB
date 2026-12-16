"""Estimate parked position dispersion from v1 updates. Distances in meters."""
import argparse
import collections
import json
import math
from pathlib import Path
from statistics import median

from feed import events


# ADS-B NACp horizontal 95% EPU upper bounds. Zero has no useful bound.
EPU_M = (None, 18520, 7408, 3704, 1852, 926, 555.6, 185.2, 92.6, 30, 10, 3)


def offset(origin, point):
    lat, lon = origin
    scale = math.pi * 6371008.8 / 180
    return ((point[1]-lon)*scale*math.cos(math.radians(lat)), (point[0]-lat)*scale)


def intervals(rows, *, with_address=False, duration_s=300, radius_m=10, speed_dkt=5):
    active = {}

    def finish(key):
        samples = active.pop(key, [])
        if samples and samples[-1][0]-samples[0][0] >= duration_s*1_000_000_000:
            yield (key, samples) if with_address else samples

    for u in rows:
        key = u['icao']
        if u.get('update_mask', 0) & 0x8000:
            yield from finish(key)
        if ('update_mask' not in u or u['flags'] & 14 != 10 or u['gs_dkt'] > speed_dkt
                or not 1 <= u['nac_p'] <= 11 or abs(u['lat_e7']) > 900000000
                or abs(u['lon_e7']) > 1800000000):
            yield from finish(key)
            continue
        if not u['update_mask'] & 1:
            continue
        t = u['event_ts_ns']
        point = u['lat_e7']/1e7, u['lon_e7']/1e7
        samples = active.get(key)
        if samples:
            dt = t-samples[-1][0]
            if not 0 < dt <= 30_000_000_000 or math.hypot(*offset(samples[0][1], point)) > radius_m:
                yield from finish(key)
        active.setdefault(key, []).append((t, point, u['nac_p']))
    for key in list(active):
        yield from finish(key)


def scatter(rows, **selection):
    groups = collections.defaultdict(list)
    counts = collections.Counter()
    for samples in intervals(rows, **selection):
        center = tuple(median(axis) for axis in zip(*(point for _, point, _ in samples)))
        counts.update({quality for _, _, quality in samples})
        for _, point, quality in samples:
            groups[quality].append(offset(center, point))
    summary = {}
    for quality, points in groups.items():
        radii = sorted(math.hypot(*p) for p in points)
        n = len(points)
        summary[quality] = dict(epu_upper_m=EPU_M[quality], samples=n, intervals=counts[quality],
                                **{f'p{q}_m': radii[math.ceil(q*n/100)-1] for q in (50, 95, 99)})
    return groups, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('updates')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    groups, summary = scatter(events(args.updates))
    if not groups:
        raise SystemExit('no qualifying intervals')
    plot(groups, summary, args.output)


def plot(groups, summary, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, len(groups), figsize=(4*len(groups), 4.5), squeeze=False)
    extent = max(1, math.ceil(max(math.hypot(*p) for points in groups.values() for p in points)))
    for ax, q in zip(axes[0], sorted(groups)):
        ax.scatter(*zip(*groups[q]), s=5, alpha=.25)
        ax.set(title=f'NACp {q}   n={len(groups[q])}   p95={summary[q]["p95_m"]:.2f} m',
               xlabel='East (m)', ylabel='North (m)', aspect='equal',
               xlim=(-extent, extent), ylim=(-extent, extent))
        ax.grid(alpha=.2)
    fig.suptitle('Dispersion around each parked interval median')
    fig.tight_layout()
    fig.savefig(output.with_suffix('.png'), dpi=150)
    output.with_suffix('.json').write_text(json.dumps(summary, indent=2)+'\n')


if __name__ == '__main__':
    main()

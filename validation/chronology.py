"""Count pairs possible without reversing observed time order."""
from bisect import bisect_left
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from identifiability import events, load_sbs_positions, spatial, assign


def ordered(edges):
    tails = []
    for row in edges:
        # Descending order prevents chaining two matches of the same update.
        for j in sorted(row, reverse=True):
            i = bisect_left(tails, j)
            if i == len(tails):
                tails.append(j)
            else:
                tails[i] = j
    return len(tails)


def measure(folder):
    meta = json.loads((folder/'feed.json').read_text())
    if meta['speed'] != 1 or not meta['records'] or meta['sent'] != meta['records']:
        raise ValueError('requires complete 1x replay')
    reports = load_sbs_positions(folder/'sbs.csv', meta)
    updates = defaultdict(list)
    for u in events(folder/'new.bin', True):
        if u.get('update_mask', 0) & 1:
            updates[f"{u['icao']:06X}"].append((u['event_ts_ns'], u['lat_e7']/1e7,
                                               u['lon_e7']/1e7))
    if not reports or not updates:
        raise ValueError('empty stream')
    count = Counter(sbs=sum(map(len, reports.values())))
    for key, points in updates.items():
        rows = sorted(reports.get(key, []), key=lambda x: x[0])
        points.sort(key=lambda x: x[0])
        edges = list(spatial(points, rows))
        count['tracker'] += len(points)
        count['unrestricted'] += len(assign(edges, True))
        count['ordered'] += ordered(edges)
        for (t, _, _), row in zip(points, edges):
            if not row:
                label = ('absent' if not rows else 'before' if t < rows[0][0]
                         else 'after' if t > rows[-1][0] else 'inside')
                count[label] += 1
        for ms in (100, 1000):
            count[f'ordered_{ms}ms'] += ordered(
                [j for j in row if abs(rows[j][0]-t) <= ms*1000000]
                for (t, _, _), row in zip(points, edges))
    return count


if __name__ == '__main__':
    print(json.dumps(measure(Path(sys.argv[1])), sort_keys=True))

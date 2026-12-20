"""Which observations can change matched status across maximum assignments?"""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from position_audit import events, load_sbs_positions
from assignment import assign, spatial


def classify(edges, partners):
    # Start at all unmatched vertices on this side. Cross any eligible
    # edge and follow the matched edge back. Reversing this alternating
    # path exchanges the exposed endpoint without changing cardinality.
    queue = list(set(range(len(edges))) - set(partners.values()))
    exposed = len(queue)
    reachable = set(queue)
    for i in queue:
        for j in edges[i]:
            if j not in partners:
                raise ValueError('augmenting path in proposed maximum')
            other = partners[j]
            if other not in reachable:
                queue.append(other)
                reachable.add(other)
    isolated = sum(not row for row in edges)
    return Counter(always_unmatched=isolated, sometimes_unmatched=len(queue)-isolated,
                   always_matched=len(edges)-len(queue), unmatched_slots=exposed)


def bounds(edges, n):
    match = assign(edges, True)
    transpose = [[] for _ in range(n)]
    for i, row in enumerate(edges):
        for j in row:
            transpose[j].append(i)
    return classify(edges, match), classify(transpose, {i:j for j,i in match.items()})


def audit(folder):
    meta = json.loads((folder/'feed.json').read_text())
    if meta['speed'] != 1 or not meta['records'] or meta['sent'] != meta['records']:
        raise ValueError('requires complete 1x replay')
    reports = load_sbs_positions(folder/'sbs.csv', meta)
    updates = defaultdict(list)
    for u in events(folder/'new.bin', True):
        if u.get('update_mask', 0) & 1:
            updates[f"{u['icao']:06X}"].append((u['event_ts_ns'],u['lat_e7']/1e7,u['lon_e7']/1e7))
    if not reports or not updates:
        raise ValueError('empty stream')
    left, right = Counter(), Counter()
    for address in reports.keys() | updates.keys():
        rows = sorted(reports.get(address, []))
        a,b = bounds(list(spatial(updates.get(address, []), rows)),len(rows))
        left.update(a)
        right.update(b)
    for counts, stream in [(left,updates),(right,reports)]:
        total = sum(map(len,stream.values()))
        if sum(counts.values())-counts['unmatched_slots'] != total:
            raise ValueError('incomplete accounting')
        counts['total'] = total
        counts['matches'] = total-counts['unmatched_slots']
    if left['matches'] != right['matches']:
        raise ValueError('cardinality mismatch')
    return dict(tracker=dict(left),sbs=dict(right))


if __name__ == '__main__':
    print(json.dumps(audit(Path(sys.argv[1])),indent=2))

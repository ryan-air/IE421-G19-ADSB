"""Trace SBS-only reports across two matchings. Never change acceptance counts."""
from collections import Counter, defaultdict, deque
from decimal import Decimal
import json
from pathlib import Path
import sys

from position_audit import Reports, events, load_sbs_positions


def trace(rows, updates, fixes):
    # Work per address. Map each emitted occurrence to its original SBS partner.
    primary = Reports(rows)
    partners = defaultdict(deque)
    for key in updates:
        t, x, y = key
        partners[key].append(primary.pop_index(t, x/1e7, y/1e7, None))
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        groups[row[3]].append(i)
    timed = {kind: Reports(rows[i] for i in ids) for kind, ids in groups.items()}
    links = {}
    previous = None
    result = Counter()
    for t, x, y, kind in fixes:
        key = t, x, y
        if partners.get(key):
            partner = partners[key].popleft()
        elif previous == (x, y):
            partner = 'unchanged'
        else:
            partner = 'unexplained'
        previous = x, y
        pool = timed.get(kind)
        idx = pool.pop_index(t, x/1e7, y/1e7, 10**9) if pool else None
        if idx is None:
            result['extra_fix'] += 1
        else:
            links[groups[kind][idx]] = partner
    result['missing_fix'] += sum(map(len, partners.values()))
    # A changed fix may have consumed a different SBS row in the original
    # assignment. Follow that row until a new fix or a missing partner ends
    # the path. Unique report ownership makes paths from free roots disjoint.
    for root in primary.live:
        result['primary_sbs_only'] += 1
        node = root
        hops = 0
        while isinstance(node, int):
            node = links.get(node, 'unmatched')
            hops += 1
            if hops > len(rows):
                raise ValueError('non-injective report assignment')
        end = 'previously_unmatched_update' if node is None else node
        result[('direct_' if hops == 1 else 'reassigned_') + end] += 1
    return result


def audit(folder):
    meta = json.loads((folder/'feed.json').read_text())
    if meta.get('speed') != 1 or not meta.get('records') or meta.get('sent') != meta['records']:
        raise ValueError('expected fully sent 1x comparison')
    sbs = load_sbs_positions(folder/'sbs.csv', meta)
    updates, fixes = defaultdict(list), defaultdict(list)
    for row in events(folder/'new.bin', True):
        if row.get('update_mask', 0) & 1:
            updates[f"{row['icao']:06X}"].append((row['event_ts_ns'], row['lat_e7'], row['lon_e7']))
    with (folder/'frames.jsonl').open() as src:
        for line in src:
            if '"pos"' not in line:
                continue
            m = json.loads(line, parse_float=Decimal)
            x, y = (round(c*10**7) for c in m['pos'][:2])
            fixes[m['icao'].upper()].append((int(m['t']*10**9), x, y, '2' if 5 <= m['tc'] <= 8 else '3'))
    if not (sbs and updates and fixes):
        raise ValueError('incomplete comparison')
    counts = Counter()
    for addr in sbs.keys() | updates.keys() | fixes.keys():
        counts.update(trace(sbs.get(addr, []), updates[addr], fixes[addr]))
    return dict(sorted(counts.items()))


if __name__ == '__main__':
    print(json.dumps(audit(Path(sys.argv[1])), indent=2))

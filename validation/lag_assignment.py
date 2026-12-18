"""Secondary minimum-lag objective with unchanged spatial eligibility."""
from collections import Counter, defaultdict, deque
import json
from pathlib import Path
import sys

from sbs_context import observations, classify, lag_stats
from position_audit import events
from assignment import assign, spatial


def minimum(edges, left, right):
    """Sparse minimum-cost assignment with a private dummy for each update.

    One extra dummy costs more than the entire real matching can cost.
    Add one to real costs as sparse matrices treat zero as a missing edge.
    """
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import min_weight_full_bipartite_matching

    n = len(left)
    if not n or not right:
        return {}
    weights, columns, offsets = [], [], [0]
    bound = 0
    for i, neighbors in enumerate(edges):
        costs = [1+abs(left[i]-right[j]) for j in neighbors]
        bound += max(costs, default=0)
        weights.extend(costs)
        columns.extend(neighbors)
        columns.append(len(right)+i)
        weights.append(0)
        offsets.append(len(columns))
    if bound + 1 >= 2**53:
        raise ValueError('assignment exceeds exact integer cost range')
    for end in offsets[1:]:
        weights[end-1] = bound + 1
    graph = csr_matrix((weights, columns, offsets), shape=(n, len(right)+n))
    rows, cols = min_weight_full_bipartite_matching(graph)
    return {int(j):int(i) for i,j in zip(rows,cols) if j < len(right)}


def audit(folder):
    by_type, empty, inputs, accepted, *_ = observations(folder)
    reports, fixes, updates = defaultdict(list), defaultdict(deque), defaultdict(list)
    for (addr, _), rows in by_type.items():
        reports[addr].extend(rows)
    for rows in accepted.values():
        for key, t, tc, x, y, source in rows:
            fixes[key[0], t, round(x*1e7), round(y*1e7)].append((key, tc, source))
    for u in events(folder/'new.bin', True):
        if u.get('update_mask', 0) & 1:
            updates[f"{u['icao']:06X}"].append((u['event_ts_ns'], u['lat_e7'], u['lon_e7']))
    if not updates:
        raise ValueError('no position updates')
    result = dict(tracker=sum(map(len, updates.values())), sbs=sum(map(len, reports.values())))
    for name in ('maximum', 'minimum_lag'):
        lags, categories, ownership = [], Counter(), Counter()
        for addr, points in updates.items():
            rows = sorted(reports[addr])
            edges = list(spatial(((t, x/1e7, y/1e7) for t,x,y in points), rows))
            match = assign(edges, True) if name == 'maximum' else minimum(
                edges, [p[0] for p in points], [r[0] for r in rows])
            used = set(match.values())
            lags.extend(rows[j][0]-points[i][0] for j,i in match.items())
            for i, (t,x,y) in enumerate(points):
                if i in used:
                    continue
                choices = fixes.get((addr,t,x,y), ())
                ownership['competing' if edges[i] else 'no_eligible_coordinate'] += 1
                if len(choices) != 1:
                    categories['ambiguous_or_missing_fix'] += 1
                    continue
                key, tc, source = choices[0]
                reason = 'outside_sbs_types' if tc > 18 else classify(inputs[key], empty[key], t, 100000000)
                categories[f'{source}/{key[1]}/{reason}'] += 1
        if len(lags)+sum(categories.values()) != result['tracker']:
            raise ValueError('incomplete accounting')
        result[name] = dict(lag=lag_stats(lags), tracker_only=categories, eligibility=ownership,
                            sbs_only=result['sbs']-len(lags), total_abs_ns=sum(map(abs,lags)))
    a, b = result['maximum'], result['minimum_lag']
    if a['lag']['matches'] != b['lag']['matches'] or a['total_abs_ns'] < b['total_abs_ns']:
        raise ValueError('secondary objective violated')
    return result


if __name__ == '__main__':
    print(json.dumps(audit(Path(sys.argv[1])), indent=2))

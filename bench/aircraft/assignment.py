"""Strict one-to-one position comparisons with fixed eligibility."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from math import floor
import json
from pathlib import Path
import resource
import sys
from time import perf_counter

from feed import events
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'legacy'))
from report_index import Reports
from compare_positions import load_sbs_positions, MATCH_DEG


def assign(edges, augment):
    """Breadth-first alternating paths avoid recursion on long stationary runs."""
    owner = {}
    for root in range(len(edges)):
        todo = [root]
        parent = {root: None}
        for left in todo:
            for right in edges[left]:
                if right not in owner:
                    while True:
                        owner[right] = left
                        if left == root:
                            break
                        left, right = parent[left]
                    break
                child = owner[right]
                if augment and child not in parent:
                    parent[child] = left, right
                    todo.append(child)
            else:
                continue
            break
    return owner


def spatial(points, rows):
    # Include adjacent bins so a boundary never hides a legal match.
    buckets = defaultdict(list)
    for i, (_, x, y, _) in enumerate(rows):
        buckets[floor(x/MATCH_DEG),floor(y/MATCH_DEG)].append(i)
    for _,x,y in points:
        a,b = floor(x/MATCH_DEG),floor(y/MATCH_DEG)
        yield sorted(i for j in range(a-1,a+2) for k in range(b-1,b+2)
                     for i in buckets.get((j,k),())
                     if abs(x-rows[i][1]) < MATCH_DEG and abs(y-rows[i][2]) < MATCH_DEG)


def compare(folder, unrestricted=False, *, keep_namespace=False):
    meta = json.loads((folder/'feed.json').read_text())
    sbs = load_sbs_positions(folder/'sbs.csv', meta, keep_namespace=keep_namespace)
    ours = defaultdict(list)
    for u in events(folder/'new.bin', True):
        if u.get('update_mask', 0) & 1:
            prefix = '~' if keep_namespace and u['flags'] & 4 else ''
            ours[f"{prefix}{u['icao']:06X}"].append((u['event_ts_ns'],u['lat_e7']/1e7,u['lon_e7']/1e7))
    n, m = (sum(map(len, group.values())) for group in (ours,sbs))
    if not min(n,m):
        raise ValueError('empty position set')
    result = dict(tracker=n, sbs=m, count_only_ceiling=min(n,m)/max(n,m),
                  lag_ns=None if unrestricted else 10**9, tolerance_deg=MATCH_DEG)
    for mode in ('repository','first','augment'):
        start = perf_counter()
        count = 0
        for address, points in ours.items():
            rows = sbs.get(address, [])
            if mode == 'repository':
                pool = Reports(rows)
                count += sum(pool.consume(*p, None if unrestricted else 10**9) for p in points)
                continue
            rows = sorted(rows)
            if unrestricted:
                count += len(assign(list(spatial(points,rows)),mode=='augment'))
                continue
            stamps = [r[0] for r in rows]
            edges = []
            for t,x,y in points:
                indices = range(bisect_left(stamps,t-10**9),bisect_right(stamps,t+10**9))
                edges.append([i for i in indices if abs(x-rows[i][1]) < MATCH_DEG
                              and abs(y-rows[i][2]) < MATCH_DEG])
            count += len(assign(edges,mode=='augment'))
        elapsed = perf_counter()-start
        result[mode] = dict(matches=count, tracker=count/n, sbs=count/m, seconds=elapsed,
                            positions_s=n/elapsed, passed=min(count/n,count/m)>=.999)
    result['process_peak_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return result


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--unrestricted',action='store_true',
                        help='use historical coordinate-only eligibility')
    parser.add_argument('--namespace-aware', action='store_true',
                        help='separate non-ICAO addresses in the tracker and SBS streams')
    args = parser.parse_args()
    result = compare(args.folder, args.unrestricted, keep_namespace=args.namespace_aware)
    if args.namespace_aware:
        result['namespace_aware'] = True
    print(json.dumps(result,indent=2))

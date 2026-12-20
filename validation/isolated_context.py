"""Mutually unique SBS time neighbors of spatially isolated changes."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sys

from identifiability import assign, events, load_sbs_positions, spatial
from sbs_context import interval


def context(inputs, stamps, kinds, t, radius=100000000):
    a, b = interval(stamps, t, radius)
    if b == a:
        return 'missing'
    if b != a+1:
        return 'multiple_reports'
    i, j = interval(inputs, stamps[a], radius)
    if j != i+1 or inputs[i] != t:
        return 'multiple_inputs'
    return kinds[a] + ('_early' if stamps[a] < t else '_nonnegative')


def causal_count(times, kinds, targets):
    graph = []
    for t in targets:
        lo, hi = interval(times, t, 100000000)
        graph.append([i for i in range(lo, hi) if times[i]>=t and kinds[i]=='blank'])
    return len(assign(graph, True))


def audit(folder):
    meta = json.loads((folder/'feed.json').read_text())
    if not meta['records'] or meta['speed'] != 1 or meta['sent'] != meta['records']:
        raise ValueError('requires complete 1x comparison')
    positions = load_sbs_positions(folder/'sbs.csv', meta)
    tracks = defaultdict(list)
    for row in events(folder/'new.bin', True):
        if row.get('update_mask', 0) & 1:
            tracks[f"{row['icao']:06X}"].append((row['event_ts_ns'],row['lat_e7'],row['lon_e7']))
    if not positions or not tracks:
        raise ValueError('empty comparison')
    isolated = Counter()
    for addr, rows in tracks.items():
        graph = spatial(((t,x/1e7,y/1e7) for t,x,y in rows), positions.get(addr, []))
        for point, edges in zip(rows, graph, strict=True):
            if not edges:
                isolated[addr, *point] += 1
    addresses = {key[0] for key in isolated}
    reports, inputs, sources = defaultdict(list), defaultdict(list), defaultdict(list)
    with (folder/'sbs.csv').open() as src:
        for line in src:
            columns = line.rstrip().split(',')
            if len(columns)<19 or columns[1]!='MSG' or columns[2] not in ('2','3'):
                continue
            addr = columns[5].upper().lstrip('~')
            if addr in addresses:
                x,y = columns[15:17]
                kind = 'populated' if x and y else 'partial' if x or y else 'blank'
                t = int(columns[0])-meta['t0_wall_ns']+meta['first_rx_ns']
                reports[addr,columns[2]].append((t,kind))
    with (folder/'frames.jsonl').open() as src:
        for line in src:
            if '"tc"' not in line:
                continue
            m = json.loads(line, parse_float=Decimal)
            addr, tc = m['icao'].upper(), m['tc']
            if addr not in addresses or not (5<=tc<=18 or 20<=tc<=22):
                continue
            key = (addr,'2' if tc<=8 else '3')
            t = int(m['t']*10**9)
            inputs[key].append(t)
            if 'pos' in m:
                x,y,source = m['pos']
                point = (addr,t,round(x*10**7),round(y*10**7))
                if point in isolated:
                    sources[point].append((key,tc,source))
    index = {k: tuple(zip(*sorted(v))) for k,v in reports.items()}
    for times in inputs.values():
        times.sort()
    results = Counter()
    targets = defaultdict(list)
    for point,n in isolated.items():
        if n!=1 or len(sources[point])!=1:
            results['unresolved'] += n
            continue
        (key,tc,source), = sources[point]
        times, kinds = index.get(key, ([],[]))
        targets[key].append(point[1])
        label = context(inputs[key], times, kinds, point[1])
        if label == 'multiple_reports':
            lo, hi = interval(times, point[1], 100000000)
            label += '_all_blank' if set(kinds[lo:hi]) == {'blank'} else '_other'
        family = 'surface' if tc<=8 else 'baro' if tc<=18 else 'gnss'
        results[f'{family}/{source}/{label}'] += 1
    ceiling = sum(causal_count(*index.get(k, ([],[])), ts) for k,ts in targets.items())
    return dict(total=sum(isolated.values()), breakdown=results, distinct_blank_ceiling=ceiling)


if __name__ == '__main__':
    print(json.dumps(audit(Path(sys.argv[1])),indent=2))

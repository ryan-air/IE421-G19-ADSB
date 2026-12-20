"""Compare isolated synthetic updates with transmitted positions, independently of SBS."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import json
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
from statistics import median
import sys

from position_audit import events, load_sbs_positions
from assignment import spatial


def distance(lat, lon, x, y):
    a = sin(radians(lat-x)/2)**2 + cos(radians(lat))*cos(radians(x))*sin(radians(lon-y)/2)**2
    return 12742017.6*asin(sqrt(min(a, 1.)))


def unique_tx(times, rx):
    start = bisect_left(times, rx-10_000_000)
    return start if bisect_right(times, rx) == start+1 else None


def analyze(folder, truth):
    meta = json.loads((folder/'feed.json').read_text())
    if meta['speed'] != 1 or meta['sent'] != meta['records']:
        raise ValueError('requires complete 1x run')
    reports = load_sbs_positions(folder/'sbs.csv', meta)
    times, coords, fixes, updates = (defaultdict(list) for _ in range(4))
    with truth.open() as f:
        for r in csv.DictReader(f):
            addr = r['icao'].upper()
            t = int(r['tx_ns'])
            if times[addr] and t < times[addr][-1]:
                raise ValueError('unordered truth')
            times[addr].append(t)
            coords[addr].append((float(r['lat']), float(r['lon'])))
    with (folder/'frames.jsonl').open() as src:
        for line in src:
            if '"pos"' in line:
                m = json.loads(line, parse_float=Decimal)
                x,y = (round(v*10**7) for v in m['pos'][:2])
                fixes[m['icao'].upper(), int(m['t']*10**9), x,y].append(m['tc'])
    for u in events(folder/'new.bin', True):
        if u.get('update_mask',0)&1:
            updates[f"{u['icao']:06X}"].append((u['event_ts_ns'],u['lat_e7'],u['lon_e7']))
    errors, unresolved, codes = defaultdict(list), Counter(), Counter()
    seen = set()
    for addr, points in updates.items():
        edges = spatial(((t,x/1e7,y/1e7) for t,x,y in points), reports.get(addr,[]))
        for (t,x,y), choices in zip(points,edges,strict=True):
            candidates = fixes.get((addr,t,x,y),[])
            tc = candidates[0] if len(candidates)==1 else -1
            kind = 'eligible' if choices else ('isolated_gnss' if 20<=tc<=22 else 'isolated_other')
            if not choices:
                codes[tc] += 1
            i = unique_tx(times[addr],t)
            if i is None or (addr,i) in seen:
                unresolved[kind] += 1
                continue
            seen.add((addr,i))
            errors[kind].append(distance(x/1e7,y/1e7,*coords[addr][i]))
    total = sum(map(len,updates.values()))
    if not total or total != sum(map(len,errors.values()))+sum(unresolved.values()):
        raise ValueError('invalid accounting')
    return dict(updates=total, unresolved=dict(unresolved), isolated_tc=dict(codes),
                error_m={k:dict(n=len(v),median=median(v),maximum=max(v),within10=sum(x<=10 for x in v))
                         for k,v in errors.items()})


if __name__ == '__main__':
    root = Path(sys.argv[1])
    print(json.dumps({m:analyze(root/'comparison'/m,root/'truth.csv')
                      for m in ['original','repair']}, indent=2,allow_nan=False))

"""Describe isolated airborne changes around surface-to-air transitions."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sys

from identifiability import events, load_sbs_positions, spatial


def changed(path):
    return Counter((f"{r['icao']:06X}",r['event_ts_ns'],r['lat_e7'],r['lon_e7'])
                   for r in events(path,True) if r.get('update_mask',0)&1)


def segments(rows):
    last_surface = None
    pending = []
    for t,tc,source,isolated in rows:
        if 5 <= tc <= 8 or source == 'global':
            if pending:
                yield last_surface,pending,None if tc<=8 else t
            pending = []
            last_surface = t if tc <= 8 else None
        else:
            pending.append((t,isolated))
    if pending:
        yield last_surface,pending,None


def isolated_changes(folder):
    meta = json.loads((folder/'feed.json').read_text())
    if meta['speed']!=1 or meta['sent']!=meta['records']:
        raise ValueError('incomplete or accelerated replay')
    reports = load_sbs_positions(folder/'sbs.csv',meta)
    tracks = defaultdict(list)
    for key,n in changed(folder/'new.bin').items():
        if n!=1:
            raise ValueError('duplicate change')
        tracks[key[0]].append(key)
    if not tracks or not reports:
        raise ValueError('empty comparison')
    missing = set()
    for addr,points in tracks.items():
        edges = spatial(((t,x/1e7,y/1e7) for _,t,x,y in points),reports.get(addr,[]))
        missing.update(k for k,e in zip(points,edges,strict=True) if not e)
    return missing


def audit(folder, disabled, unreferenced):
    missing = isolated_changes(folder)
    controls = [changed(path) for path in (disabled,unreferenced)]
    if not all(controls):
        raise ValueError('empty control')
    result = Counter(total=len(missing))
    series = defaultdict(list)
    with (folder/'frames.jsonl').open() as src:
        for line in src:
            if '"pos"' not in line:
                continue
            m = json.loads(line,parse_float=Decimal)
            addr,t = m['icao'].upper(),int(m['t']*10**9)
            x,y,source = m['pos']
            key = addr,t,round(x*10**7),round(y*10**7)
            hit = key in missing
            if hit:
                missing.remove(key)
                if m['tc']>8:
                    result[f"DF{m['df']}_TC{m['tc']}_{source}"] += 1
                    for name,c in zip(('disabled','unreferenced'),controls):
                        result[name+'_retained'] += int(key in c)
            series[addr].append((t,m['tc'],source,hit))
    result['unjoined'] = len(missing)
    examples = []
    for rows in series.values():
        for surface,run,end in segments(sorted(rows,key=lambda r:r[0])):
            if not any(hit for _,hit in run):
                continue
            start = run[0][0]
            examples.append(dict(local=len(run),isolated=sum(hit for _,hit in run),
                                 prior_surface_gap_s=None if surface is None else (start-surface)/1e9,
                                 to_global_s=None if end is None else (end-start)/1e9))
    return dict(counts=result,runs=examples)


if __name__ == '__main__':
    print(json.dumps(audit(*map(Path,sys.argv[1:])),indent=2))

"""How much SBS surplus can unchanged accepted fixes explain at fixed cardinality?"""
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sys

from identifiability import assign, events, load_sbs_positions, spatial


def capacity(primary, extra):
    base = assign(primary,True)
    fixed = assign([[j for j in seq if j not in base] for seq in extra],True)
    joint = assign(primary+extra,True)
    if sum(i<len(primary) for i in joint.values()) != len(base):
        raise ValueError('changed primary cardinality')
    return Counter(matches=len(base),fixed=len(fixed),flexible=len(joint)-len(base))


def audit(folder):
    meta = json.loads((folder/'feed.json').read_text())
    if meta['speed']!=1 or not meta['records'] or meta['records']!=meta['sent']:
        raise ValueError('requires complete 1x replay')
    reports = load_sbs_positions(folder/'sbs.csv',meta)
    primary = defaultdict(list)
    extra = defaultdict(list)
    emitted = Counter()
    for u in events(folder/'new.bin',True):
        if u.get('update_mask',0)&1:
            addr = f"{u['icao']:06X}"
            t,x,y = u['event_ts_ns'],u['lat_e7'],u['lon_e7']
            emitted[addr,t,x,y] += 1
            primary[addr].append((t,x/1e7,y/1e7))
    if not reports or not primary:
        raise ValueError('empty input')
    counts = Counter()
    last = {}
    with (folder/'frames.jsonl').open() as src:
        for line in src:
            if '"pos"' not in line:
                continue
            r = json.loads(line,parse_float=Decimal)
            addr = r['icao'].upper()
            t = int(r['t']*10**9)
            xy = tuple(int(round(v*10**7)) for v in r['pos'][:2])
            key = (addr,t,*xy)
            if emitted[key]:
                emitted[key] -= 1
            elif last.get(addr)==xy:
                extra[addr].append((t,xy[0]/1e7,xy[1]/1e7,'2' if 5<=r['tc']<=8 else '3'))
            else:
                counts['unexplained_no_change'] += 1
            last[addr] = xy
    counts['emitted_without_fix'] = sum(emitted.values())
    for addr in primary.keys() | reports.keys() | extra.keys():
        rows = sorted(reports.get(addr,[]))
        changes = primary.get(addr,[])
        refresh = extra.get(addr,[])
        left = list(spatial(changes,rows))
        right = [[j for j in adj if abs(rows[j][0]-t)<=10**9 and rows[j][3]==kind]
                 for (t,_,_,kind),adj in zip(refresh,spatial([r[:3] for r in refresh],rows),strict=True)]
        counts.update(capacity(left,right))
        counts.update(tracker=len(left),sbs=len(rows),refresh=len(right))
    counts['surplus'] = counts['sbs']-counts['matches']
    counts['unsupported'] = counts['surplus']-counts['flexible']
    return counts


if __name__=='__main__':
    for folder in sys.argv[1:]:
        print(json.dumps(audit(Path(folder))),flush=True)

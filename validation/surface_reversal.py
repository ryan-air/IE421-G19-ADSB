"""Retrospective spatial detour around accepted DF18 global surface changes."""
from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path
from statistics import median
import sys

from anchor_motion import motion, SECOND
from transition_context import isolated_changes


def detour(a,b,c,seconds):
    if not 0<b[0]-a[0]<=seconds*SECOND or not 0<c[0]-b[0]<=seconds*SECOND:
        return None
    def distance(x,y):
        return motion(x,y,[])['distance_m']
    return max(0,(distance(a,b)+distance(b,c)-distance(a,c))/2)


def histories(folder):
    missing = isolated_changes(folder)
    history = defaultdict(list)
    with (folder/'frames.jsonl').open() as src:
        for line in src:
            if '"pos"' not in line:
                continue
            r = json.loads(line,parse_float=Decimal)
            t,addr = int(r['t']*SECOND),r['icao'].upper()
            x,y,method = r['pos']
            key = (addr,t,round(x*10**7),round(y*10**7))
            surface = 5<=r['tc']<=8
            target = surface and r['df']==18 and method=='global'
            history[addr].append(((t,float(x),float(y)),surface,target,key in missing,
                                   r["hex"],key[2:]))
    return history.values()


def observations(history, gap):
    for rows in history:
        for i,(point,_,target,case,payload,xy) in enumerate(rows):
            if not target:
                continue
            value = None
            if i and i+1<len(rows) and rows[i-1][1] and rows[i+1][1]:
                value = detour(rows[i-1][0],point,rows[i+1][0],gap)
            yield payload,point[0],xy,case,value


def audit(folder):
    history = histories(folder)
    results = {}
    for gap in (3,10,30):
        groups = defaultdict(list)
        for _,_,_,case,value in observations(history,gap):
            groups['isolated' if case else 'other'].append(value)
        results[gap] = {}
        for k,v in groups.items():
            valid = [x for x in v if x is not None]
            results[gap][k] = dict(total=len(v),eligible=len(valid),
                                   median_m=median(valid) if valid else None,
                                   over_10m=sum(x>10 for x in valid))
    return results


if __name__ == '__main__':
    print(json.dumps([audit(Path(p)) for p in sys.argv[1:]],indent=2))

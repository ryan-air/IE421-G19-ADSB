"""Follow DF18 global surface fixes through an isolated readsb prefix trace."""
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import islice
import json
from pathlib import Path
import sys

from local_decisions import read_records
from transition_context import isolated_changes


def classify(events):
    # readsb can call accept_cpr twice for one input after position_bad.
    # Require the explicit reset trace, never infer it from duplicate INPUT.
    if any(tag=='RESEED' for tag,_,_ in events):
        tags = [tag for tag,_,_ in events]
        if (tags==['INPUT','LIMIT','SPEED','GLOBAL','RESEED','INPUT','OUTPUT']
                and events[4][1:]==(0,0) and events[5][1:]==(events[0][1],0)
                and classify(events[:4]+events[6:])=='speed_exceeds_limit'):
            return 'speed_exceeds_limit_reseed'
        return 'ambiguous'
    stages = defaultdict(list)
    for tag,a,b in events:
        stages[tag].append((a,b))
    if any(len(v)>1 for v in stages.values()):
        return 'ambiguous'
    if not stages['OUTPUT']:
        return 'no_output_trace'
    if any(stages['OUTPUT'][0]):
        return 'populated'
    if stages['REJECT']:
        src,old = stages['REJECT'][0]
        return f'blank_rejected_{src}_vs_{old}'
    if stages['SPEED']:
        if not stages['GLOBAL'] or stages['GLOBAL'][0][0]!=-2:
            return 'inconsistent_speed_trace'
        if not stages['LIMIT']:
            return 'speed_no_limit'
        distance,limit = stages['LIMIT'][0]
        if not 0<=min(distance,limit)<=max(distance,limit)<2100000000:
            return 'speed_unmeasured'
        return 'speed_exceeds_limit' if distance>limit else 'speed_other'
    if stages['GLOBAL']:
        result,old = stages['GLOBAL'][0]
        return f'blank_global_{result}_prior_{old}'
    if stages['LOCAL']:
        return 'blank_local'
    return 'blank_no_decode'


def audit(folder, trace, meta):
    run = json.loads(meta.read_text())
    if run['speed']!=1 or not run['records'] or run['records']!=run['sent']:
        raise ValueError('incomplete prefix')
    isolated = isolated_changes(folder)
    ticks = defaultdict(list)
    uses = Counter()
    records = read_records(folder/'t.adsbrec')
    for ns,tick,line,_,_,payload in islice(records,run['records']):
        if line!=0:
            raise ValueError('multiple lines')
        tick &= (1<<48)-1
        uses[tick] += 1
        if payload[0]>>3==18:
            ticks[ns,bytes(payload).hex()].append(tick)
    if uses.total()!=run['records']:
        raise ValueError('prefix too long')
    events = defaultdict(list)
    with trace.open() as src:
        for row in src:
            if row.startswith(('RESEED ','INPUT ','OUTPUT ','GLOBAL ','LOCAL ','REJECT ','SPEED ','LIMIT ')):
                tag,tick,a,b = row.split()
                events[int(tick)].append((tag,int(a),int(b)))
    counts = defaultdict(Counter)
    seen = set()
    margins = defaultdict(list)
    with (folder/'frames.jsonl').open() as src:
        for row in src:
            if '"pos"' not in row:
                continue
            r = json.loads(row,parse_float=Decimal)
            x,y,method = r['pos']
            if r['df']!=18 or not 5<=r['tc']<=8 or method!='global':
                continue
            t = int(r['t']*10**9)
            key = t,r['hex'].lower()
            if key in seen:
                raise ValueError('duplicate accepted input')
            seen.add(key)
            point = (r['icao'].upper(),t,round(x*10**7),round(y*10**7))
            group = 'isolated' if point in isolated else 'other'
            candidates = ticks.get(key,[])
            if not candidates:
                counts[group]['outside_or_missing'] += 1
            elif len(candidates)!=1 or uses[candidates[0]]!=1:
                counts[group]['ambiguous_input'] += 1
            else:
                stages = events[candidates[0]]
                label = classify(stages)
                counts[group][label] += 1
                if label in ('speed_exceeds_limit','speed_exceeds_limit_reseed'):
                    margins[group].extend((x-y)/100 for tag,x,y in stages if tag=='LIMIT')
    if not seen:
        raise ValueError('no target')
    if margins:
        from statistics import median
        counts['excess_m'] = {k:[min(v),median(v),max(v)] for k,v in margins.items()}
    return counts


if __name__ == '__main__':
    print(json.dumps(audit(*map(Path,sys.argv[1:])),indent=2))

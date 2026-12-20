"""Link isolated local DF17 changes to readsb local CPR return values."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sys

from transition_context import isolated_changes
from feeder import read_records


def decision(result, allow, age_ms, max_range, receiver):
    if allow not in (0,1) or receiver not in (0,1) or max_range<0 or age_ms<0:
        raise ValueError('invalid trace fields')
    if result == -1 and not (allow and age_ms < 600000):
        if not receiver or max_range == 0 or max_range >= 360*1852:
            return 'neither_reference'
    return {1:'aircraft',2:'receiver',-1:'other_failure',-2:'implausible'}[result]


def summarize(targets, records, trace, groups=None):
    ticks = defaultdict(list)
    occurrences = Counter()
    for ns, tick, line, _, _, payload in records:
        if line != 0:
            raise ValueError('requires single line')
        tick &= (1 << 48)-1
        occurrences[tick] += 1
        key = ns, bytes(payload).hex()
        if key in targets:
            ticks[key].append(tick)
    by_tick = defaultdict(list)
    for line in trace:
        if line.startswith('LOCAL '):
            tick,*fields = map(int,line.split()[1:])
            by_tick[tick].append(fields)
    outcomes = defaultdict(Counter)
    for key in targets:
        counts = outcomes[groups[key] if groups is not None else 'all']
        ids = ticks[key]
        if len(ids)!=1 or occurrences[ids[0]]!=1:
            counts['ambiguous_or_missing_input'] += 1
        elif len(by_tick[ids[0]])!=1:
            counts['ambiguous_or_missing_trace'] += 1
        else:
            fields = by_tick[ids[0]][0]
            counts[decision(*fields)] += 1
    result = {name:dict(targets=sum(counts.values()),outcomes=counts)
              for name,counts in sorted(outcomes.items())}
    return result if groups is not None else result['all']


def audit(folder, trace, meta):
    missing = isolated_changes(folder)
    run = json.loads(meta.read_text())
    original = json.loads((folder/'feed.json').read_text())
    if run['speed']!=1 or run['records']!=run['sent'] or run['sent']!=original['sent']:
        raise ValueError('requires complete matched 1x replay')
    groups = {}
    with (folder/'frames.jsonl').open() as lines:
        for line in lines:
            if '"pos"' not in line:
                continue
            r = json.loads(line,parse_float=Decimal)
            lat,lon,src = r['pos']
            ns = int(r['t']*10**9)
            key = r['icao'].upper(),ns,round(lat*10**7),round(lon*10**7)
            isolated = key in missing
            missing.discard(key)
            tc = r['tc']
            if 5<=tc<=8 or (r['df']==17 and 9<=tc<=18 and src=='local'):
                group = 'surface_'+src if tc<=8 else 'baro_local'
                target = ns,r['hex'].lower()
                if target in groups:
                    raise ValueError('duplicate accepted input')
                groups[target] = group+('_isolated' if isolated else '_other')
    if missing or not groups:
        raise ValueError('incomplete join or no target')
    with trace.open() as lines:
        return summarize(groups,read_records(folder/'t.adsbrec'),lines,groups)


if __name__ == '__main__':
    print(json.dumps(audit(*map(Path,sys.argv[1:])),indent=2))

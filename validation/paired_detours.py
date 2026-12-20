"""Check whether surface detours recur on both receivers at the same transmission."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from surface_reversal import histories, observations


def flags(folder):
    for payload,t,xy,case,d in observations(histories(folder),10):
        yield payload,t,xy,case,None if d is None else d>10


def compare(left,right):
    lookup = defaultdict(list)
    for payload,*row in right:
        lookup[payload].append(row)
    result = Counter()
    used = set()
    for payload,time,xy,case,large in left:
        group = ('isolated' if case else 'other') + ('_large' if large else '_rest')
        matches = [r for r in lookup[payload] if abs(time-r[0])<=5000]
        if not matches:
            result[group+'/no_common_global'] += 1
            continue
        if len(matches)!=1 or (payload,matches[0][0]) in used:
            raise ValueError('ambiguous pairing')
        t,pos,other,flag = matches[0]
        used.add((payload,t))
        result[group+f'/equal_{xy==pos}/isolated_{other}/large_{flag}'] += 1
    return result


if __name__ == '__main__':
    a,b = [list(flags(Path(p))) for p in sys.argv[1:]]
    print(json.dumps([compare(a,b),compare(b,a)],indent=2))

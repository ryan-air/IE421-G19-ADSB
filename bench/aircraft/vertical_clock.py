"""Pressure-height timing check with peaks defined by other aircraft's latitude."""
from collections import defaultdict
import json
from pathlib import Path
import sys

import numpy as np

from raw_clock import peak_times
from raw_clock import observations
from split_beast import frames


def pressure(m):
    if not 9<=m[4]>>3<=18:
        return None
    code = (m[5]<<4)|(m[6]>>4)
    if code&16:
        return 25*((code>>1 & 0x7f0)|(code&15))-1000


def rate(m):
    if m[4]>>3==19 and 1<=m[4]&7<=4 and m[8]&16:
        raw = ((m[8]&7)<<6)|(m[9]>>2)
        if raw:
            return (raw-1)*(-64 if m[8]&8 else 64)


def intervals(source):
    rates, last = {}, {}
    for timestamp,_,body in source:
        m = body[1:]
        if m[0]>>3!=17:
            continue
        key = m[1:4]
        t = timestamp/12000
        v = rate(m)
        if v is not None:
            rates[key] = (t,v)
        h = pressure(m)
        if h is None or key not in rates:
            continue
        when, v = rates[key]
        if t-when>2000 or abs(v)<1500:
            last.pop(key,None)
            continue
        if key not in last:
            last[key] = t,h,v
            continue
        start,prev,old = last[key]
        if abs(v-old)>256:
            last[key] = t,h,v
            continue
        if t-start < 4000:
            continue
        last[key] = t,h,v
        if t-start <= 6000:
            yield key,start,t,(h-prev)*120/(old+v)-(t-start)/1000


def summary(rows,peaks):
    groups = defaultdict(list)
    for key,a,b,error in rows:
        matches = peaks[int.from_bytes(key,'big')%4]
        label = ('cross' if any(a<=p<=b for p in matches) else
                 'buffer' if any(a-3000<=p<=b+3000 for p in matches) else 'other')
        groups[label].append((key,error))
    return {k:dict(addresses=len({a for a,_ in values}),n=len(values),
                   excess_s=np.quantile([v for _,v in values],[.1,.5,.9]).tolist(),
                   over_one=sum(v>1 for _,v in values))
            for k,values in groups.items()}


def check(path):
    peaks = peak_times(observations(path))
    return summary(intervals(frames(path.read_bytes())),peaks)


if __name__=='__main__':
    print(json.dumps({p.stem:check(p) for p in map(Path,sys.argv[1:])},indent=2))

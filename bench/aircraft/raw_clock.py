"""Screen same-parity raw airborne latitude for shared timing discontinuities."""
from collections import defaultdict
import json
import math
from pathlib import Path
import sys

import numpy as np

from split_beast import frames
from velocity_clock import vector


def excess(first, second, odd, speed, elapsed):
    # Same CPR latitude grid. Wrap the residue into the nearest half-cell.
    count = (second-first+65536)%131072-65536
    distance = count * (2*math.pi*6371008.8) / ((60-odd)*131072)
    return distance/speed-elapsed


def observations(path):
    last = {}
    speeds = {}
    for tick,_,body in frames(path.read_bytes()):
        m = body[1:]
        if m[0]>>3 != 17:
            continue
        t = tick/12000000
        addr = m[1:4]
        v = vector(m)
        if v:
            speeds[addr] = t,v[1]
        if not 9 <= m[4]>>3 <= 18 or addr not in speeds:
            continue
        odd = m[6]>>2 & 1
        code = (int.from_bytes(m[6:11],'big')>>17)&131071
        ts,ns = speeds[addr]
        old = last.get((addr,odd))
        last[addr,odd] = t,code,ns,t-ts
        if not old:
            continue
        s,prev,prior,age = old
        if max(age,t-ts)>2 or not 0.3<=t-s<=3 or abs(ns)<60 or abs(ns-prior)>5:
            continue
        yield addr,s,t,excess(prev,code,odd,(ns+prior)/2,t-s)


def scan(rows, threshold=.6):
    bins = defaultdict(dict)
    n = 0
    for addr,start,end,value in rows:
        if abs(value)<=threshold:
            continue
        n += 1
        for k in range(math.ceil(start*10),math.ceil(end*10)):
            bins[k][addr] = value
    peaks = []
    for t in sorted(bins,key=lambda x:(-len(bins[x]),x)):
        if len(bins[t])<5:
            break
        if any(abs(t-p[0])<=30 for p in peaks):
            continue
        vals = list(bins[t].values())
        peaks.append((t,len(vals),float(np.median(vals))))
    return dict(exceedances=n,peaks=sorted(peaks))


def peak_times(rows):
    rows = [r for r in rows if r[-1] > 0]
    return {fold: [t*100 for t,_,_ in scan(
        r for r in rows if int.from_bytes(r[0],'big')%4 != fold)['peaks']]
            for fold in range(4)}


def profile(path):
    rows = list(observations(path))
    return dict(n=len(rows), addresses=len({r[0] for r in rows}),
                positive=scan(r for r in rows if r[3]>0),
                negative=scan(r for r in rows if r[3]<0))


if __name__=='__main__':
    print(json.dumps({Path(p).stem:profile(Path(p)) for p in sys.argv[1:]},indent=2))

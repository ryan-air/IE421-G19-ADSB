"""Check displacement against integrated uncorrected DF17 TC19 velocity."""
from bisect import bisect_left
from collections import defaultdict
import json
import math
from pathlib import Path
import sys

import numpy as np

from parked import offset
import gzip
from split_beast import frames


def read(path):
    with gzip.open(path, "rt") as src:
        yield from map(json.loads, src)


def vector(m):
    if len(m)!=14 or m[0]>>3!=17 or m[4] not in (153,154):
        return None
    east = ((m[5]&3)<<8) | m[6]
    north = (m[7]&127)*8 + (m[8]>>5)
    if not east or not north:
        return None
    scale = (1 if m[4]==153 else 4)*1852/3600
    return (math.copysign((east-1)*scale,-1 if m[5]&4 else 1),
            math.copysign((north-1)*scale,-1 if m[7]&128 else 1))


def integrate(samples, start, end):
    if end<=start:
        raise ValueError('unordered endpoints')
    i = bisect_left(samples,(start,))
    j = bisect_left(samples,(end,))
    if i==len(samples) or j==len(samples):
        return None
    if samples[i][0] != start:
        i -= 1
    if i<0:
        return None
    dx = dy = 0
    for k in range(i,j):
        t,x,y = samples[k]
        u,a,b = samples[k+1]
        if u-t>3000 or u<=t:
            return None
        left,right = max(start,t),min(end,u)
        weight = ((left-t)+(right-t))/(2*(u-t))
        dx += (x+weight*(a-x))*(right-left)/1000
        dy += (y+weight*(b-y))*(right-left)/1000
    return dx,dy


def study(beast, tracks):
    velocities = defaultdict(list)
    for tick,_,body in frames(beast.read_bytes()):
        v = vector(body[1:])
        if v:
            velocities[body[2:5].hex().upper()].append((tick/12000,*v))
    stats = defaultdict(int)
    residuals = []
    identities = set()
    for flight in read(tracks):
        samples = velocities[flight['icao']]
        anchor = flight['points'][0]
        for point in flight['points'][1:]:
            start,end = anchor['timestamp'],point['timestamp']
            if end-start<10000:
                continue
            prior,anchor = anchor,point
            stats['attempts'] += 1
            if end-start>12000:
                stats['long'] += 1
                continue
            predicted = integrate(samples,start,end)
            if predicted is None:
                stats['missing'] += 1
                continue
            distance = math.hypot(*predicted)
            if distance<500:
                stats['short'] += 1
                continue
            def xy(p):
                return p['lat'],p['lon']
            delta = offset(xy(prior),xy(point))
            identities.add(flight['icao'])
            residuals.append([math.hypot(*delta)/distance,math.dist(predicted,delta)])
    out = dict(stats,eligible=len(residuals),addresses=len(identities))
    if residuals:
        out['ratio_and_error_m'] = np.quantile(residuals,[.05,.5,.95],axis=0).tolist()
    return out


if __name__ == '__main__':
    old, new = map(Path,sys.argv[1:])
    result = {}
    for rx in (1,2):
        result[f'dec8-rx{rx}'] = study(old/f'rx{rx}.beast',old/f'ref{rx}-tracks.gz')
        for j in range(3):
            key = f'{j}rx{rx}'
            result[key] = study(new/(key+'.beast'),new/(key+'-tracks.gz'))
    print(json.dumps(result,indent=2,allow_nan=False))

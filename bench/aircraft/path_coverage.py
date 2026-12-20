"""Seven checkpoint coverage on complete forecast paths only."""
import json
import math
import sys

import numpy as np

from session_transfer import DAY5, HALF, read

H = ('1','2','5','10','20','30','60')


def windows(rows,start,length):
    seen = set()
    complete = []
    for r in rows:
        now = r['now']
        if not start+60000<=now<start+length-63000:
            continue
        key = r['id'],now
        if key in seen:
            raise ValueError('duplicate origin')
        seen.add(key)
        if not all(h in r['gaps'] for h in H):
            continue
        rate = r['direct'] if r['direct'] is not None else r['posRate']
        errors = np.array([r['gaps'][h][2] for h in H])
        raw = np.array([r['gaps'][h][4] for h in H])
        if any(not np.isfinite(x).all() or (x<0).any() for x in (errors,raw)):
            raise ValueError('invalid distances')
        complete.append((r['icao'],r['id'],rate is not None and 1<=abs(rate)<=6,errors,raw))
    return complete,len(seen)


def quantile(x):
    k = math.ceil(.95*(len(x)+1))
    if k>len(x):
        raise ValueError('insufficient calibration')
    return np.partition(x,k-1,axis=0)[k-1]


def fit(scale,cal):
    for i in (0,1):
        if {r[i] for r in scale} & {r[i] for r in cal}:
            raise ValueError('shared scale and calibration')
    pooled = quantile(np.array([r[3] for r in scale]))
    shape = {}
    for active in (False,True):
        group = [r for r in scale if r[2]==active]
        shape[active] = (quantile(np.array([r[3] for r in group]))
                         if len(group)>=100 and len({r[0] for r in group})>=10 else pooled)
        if min(shape[active])<=0:
            raise ValueError('zero scale')
    ratios = np.array([r[3]/shape[r[2]] for r in cal])
    maxima = ratios.max(axis=1)
    joint = quantile(maxima)
    conditional = {}
    for active in (False,True):
        indices = [i for i,r in enumerate(cal) if r[2]==active]
        if len(indices)>=100 and len({cal[i][0] for i in indices})>=10:
            conditional[active] = quantile(maxima[indices])
    return shape,quantile(ratios),joint,conditional


def scored(train,cal,test):
    output = []
    for fold in range(4):
        def part(row):
            return (int(row[0],16)-fold)%4
        a = [r for r in train if part(r)>=2]
        b = [r for r in cal if part(r)==1]
        c = [r for r in test if part(r)==0]
        if not c:
            continue
        if {r[1] for r in a+b} & {r[1] for r in c}:
            raise ValueError('shared test segment')
        shapes,marginal,joint,conditional = fit(a,b)
        for addr,segment,active,e,raw in c:
            output.append((addr,active,e,raw,shapes[active]*marginal,shapes[active]*joint,
                           shapes[active]*conditional.get(active,joint),segment))
    if not output or len(output)!=len(test):
        raise ValueError('empty or dropped test set')
    return output


def run(train,cal,test):
    output = scored(train,cal,test)
    result = {}
    for name,group in [('all',output),('active',[r for r in output if r[1]])]:
        d = dict(n=len(group),addresses=len({r[0] for r in group}))
        result[name] = d
        if not group:
            continue
        errors = np.array([r[2] for r in group])
        for i,label in enumerate(('raw','marginal','joint','conditional'),3):
            radii = np.array([r[i] for r in group])
            hits = errors<=radii
            d[label] = dict(covered=int(hits.all(axis=1).sum()),
                            mean_radius_m=radii.mean(axis=0).tolist(),
                            by_horizon=hits.mean(axis=0).tolist())
    return result


if __name__ == '__main__':
    rows = list(read(sys.argv[1]))
    a,b = [windows(rows,DAY5+i*HALF//2,HALF//2) for i in (0,1)]
    sets = [windows(rows,DAY5+HALF,HALF)]
    sets.extend(windows(read(p),0,1171000) for p in sys.argv[2:])
    print(json.dumps(dict(training=[(len(x),n) for x,n in (a,b)],
                          studies=[dict(eligible=n,**run(a[0],b[0],x)) for x,n in sets]),
                     allow_nan=False,indent=2))

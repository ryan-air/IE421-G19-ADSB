"""Day-five address-disjoint evaluation. All distances in metres.

The 33-column float32 schema is written by research_windows.mjs:
0:7 partition, segment, address, cohort, geometry, horizon, NACp
7:10 latitude, longitude, feet
10:22 four past ECEF velocities
22:31 extrapolation delta, Kalman residual, truth residual
31:33 cone radius and spatial bin identifier.
"""
import gzip
import json
import sys
from time import perf_counter
import numpy as np
from recurrent import predict

GROUPS = ('ORD-climb','ORD-descent','MDW-climb','MDW-descent')


def partition(x, fold):
    held = x[:,2].astype(int) % 4 == fold
    return x[(x[:,0]==0)&~held], x[(x[:,0]==1)&~held], x[(x[:,0]==2)&held]


def features(x):
    return (x[:,[7,8,9,19,20,21]]-[42,-87.8,0,0,0,0])/[.1,.14,5000,60,60,60]


def clusters(train, query):
    """K-means on current position and recent velocity. No endpoint or airport."""
    z = features(train)
    centers = z[np.random.default_rng(421).choice(len(z),64,replace=False)]
    def nearest(a):
        return (centers @ a.T*2-(centers**2).sum(1)[:,None]).argmax(0)
    for _ in range(8):
        labels = nearest(z)
        totals = np.zeros_like(centers)
        np.add.at(totals,labels,z)
        n = np.bincount(labels,minlength=64)
        centers[n>0] = totals[n>0]/n[n>0,None]
    return nearest(z), nearest(features(query))


def mixture(k, b, y):
    delta = b-k
    return float(np.clip(((y-k)*delta).sum()/max(1,(delta**2).sum()),0,1))


def fit(train, cal, test):
    if len(train)<64 or not len(cal) or not len(test):
        raise ValueError('insufficient training, calibration or test data')
    if np.intersect1d(np.r_[train[:,2],cal[:,2]],test[:,2]).size:
        raise ValueError('held-out address reused')
    query = np.vstack((cal,test))
    y = train[:,28:31]
    delta = train[:,22:25]
    slope = (delta*y).sum()/max(1,(delta**2).sum())
    a = query[:,22:25]*slope
    left,right = clusters(train,query)
    residual = np.zeros((64,3))
    np.add.at(residual,left,y)
    cluster = (residual/(np.bincount(left,minlength=64)[:,None]+5))[right]
    # The integer bin is an opaque key for a fixed grid, never a numeric feature.
    inputs, targets = train[:,32].astype(int), query[:,32].astype(int)
    size = max(inputs.max(),targets.max())+1
    totals = np.zeros((size,3))
    np.add.at(totals,inputs,y)
    b = (totals/(np.bincount(inputs,minlength=size)[:,None]+5))[targets]
    k = query[:,25:28]
    truth = query[:,28:31]
    n = len(cal)
    w = mixture(k[:n],b[:n],truth[:n])
    hybrid = k+w*(b-k)
    quality = hybrid.copy()
    for q in np.unique(cal[:,6]):
        idx = cal[:,6]==q
        if idx.sum()>=100:
            weight = mixture(k[:n][idx],b[:n][idx],truth[:n][idx])
            mask = query[:,6]==q
            quality[mask] = k[mask]+weight*(b[mask]-k[mask])
    lstm = predict(train[:,10:22].reshape(-1,4,3),y,test[:,10:22].reshape(-1,4,3))
    models = [k[n:],a[n:],cluster[n:],hybrid[n:],quality[n:],lstm,b[n:]]
    errors = np.column_stack([np.linalg.norm(p-truth[n:],axis=1) for p in models])
    validation = np.linalg.norm(hybrid[:n]-truth[:n],axis=1)
    bounds = np.quantile(validation,[.5,.8,.95],method='higher')
    return errors, bounds, w


def summarize(rows, errors, bounds):
    ids, index = np.unique(rows[:,2],return_inverse=True)
    paired = errors[:,3]-errors[:,0]
    changes = np.bincount(index,weights=paired)/np.bincount(index)
    result = dict(segments=len(np.unique(rows[:,1])),addresses=len(ids),windows=len(rows),
                  paired_address_mean_m=changes.mean(),
                  coverage=(errors[:,3,None]<=bounds).mean(0).tolist(),
                  cone95=float((errors[:,0]<=rows[:,31]).mean()))
    if len(ids) >= 10:
        draws = np.random.default_rng(421).choice(changes,(2000,len(ids))).mean(1)
        result['bootstrap95_m'] = np.quantile(draws,[.025,.975]).tolist()
    for i,name in enumerate(['kalman','history','cluster','hybrid','nac','lstm','spatial']):
        e = errors[:,i]
        result[name] = [e.mean(),*np.quantile(e,[.5,.95]).tolist()]
    ref = errors[:,0].mean()
    result['hybrid_gain_pct'] = 100*(1-errors[:,3].mean()/ref) if ref else None
    return result


def experiment(data):
    result = {}
    for h in (30,60,120):
        start = perf_counter()
        parts = []
        for fold in range(4):
            train,cal,test = partition(data[data[:,5]==h],fold)
            if not len(test):
                continue
            e,b,w = fit(train,cal,test)
            parts.append((test,e,np.tile(b,(len(e),1)),w))
        if not parts:
            raise ValueError(f'no test windows at {h} seconds')
        rows,errors,bounds = [np.vstack([p[j] for p in parts]) for j in range(3)]
        groups = {'all':summarize(rows,errors,bounds)}
        for i,name in enumerate(GROUPS):
            idx = rows[:,3]==i
            if idx.any():
                groups[name] = summarize(rows[idx],errors[idx],bounds[idx])
        result[h] = dict(groups=groups,weights=[p[3] for p in parts],seconds=perf_counter()-start)
    return result


def load(path):
    with gzip.open(path) as f:
        data = np.frombuffer(f.read(),dtype='<f4').reshape(-1,33).astype(float)
    if not np.isfinite(data).all():
        raise ValueError('nonfinite window')
    if not len(data) or np.any(data[:,32]<0) or np.any(data[:,32]>=len(data)):
        raise ValueError('empty or invalid spatial bins')
    return data


if __name__=='__main__':
    print(json.dumps(experiment(load(sys.argv[1])),indent=2,allow_nan=False))

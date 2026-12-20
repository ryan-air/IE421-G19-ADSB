"""Compare paired 120 s hybrid effects without using receiver identity as truth."""
import json
from pathlib import Path
import subprocess
import sys
import numpy as np
from holdout import load, fit, partition
from session_transfer import read, DAY5


def axis(path, rows):
    segments = list(read(path))
    for seg in segments:
        for point in seg['points']:
            point['timestamp'] += DAY5
    cmd = ['node', Path(__file__).with_name('origin_clock.mjs')]
    clocks = subprocess.check_output(cmd, input=''.join(json.dumps(s)+'\n' for s in segments),
                                     text=True)
    points = np.array([json.loads(line) for line in clocks.splitlines()]).reshape(-1,5)
    if not np.array_equal(points[:,[0,2,3,4]].astype('<f4'), rows[:,[2,7,8,9]]):
        raise ValueError('origin reconstruction mismatch')
    return points[:,1]


def pair(left, right, tolerance_ms=100):
    # Each series has a much larger spacing than twice this tolerance.
    for v in (left, right):
        if np.any(np.diff(v) <= 2*tolerance_ms):
            raise ValueError('ambiguous origins')
    i = j = 0
    while i < len(left) and j < len(right):
        if abs(left[i]-right[j]) <= tolerance_ms:
            yield i,j
            i += 1
            j += 1
        elif left[i] < right[j]:
            i += 1
        else:
            j += 1


def evaluate(matrix, labels, paths):
    if len(paths) != 2:
        raise ValueError("two final views required")
    data = matrix[matrix[:,5] == 120]
    groups = np.array([labels[str(int(k))] for k in data[:,1]])
    delta = np.full(len(data),np.nan)
    for fold in range(4):
        train, cal, test = partition(data,fold)
        if np.any(groups[data[:,0] != 2]):
            raise ValueError('external fitting')
        errors, _, _ = fit(train,cal,test)
        delta[(data[:,0]==2)&(data[:,2]%4==fold)] = errors[:,3]-errors[:,0]
    out = {}
    clocks = {k: axis(path,data[groups==k]) for k,path in enumerate(paths,5)}
    for cohort in range(4):
        sides = []
        for k in clocks:
            ids = np.flatnonzero(groups==k)
            side = {}
            for idx,t in zip(ids,clocks[k]):
                if data[idx,3]==cohort:
                    side.setdefault(data[idx,2],[]).append((t,delta[idx]))
            sides.append(side)
        left,right = sides
        shared = left.keys() & right.keys()
        out[cohort] = {}
        for tol in (100,1000,5000,10000):
            paired = []
            counts = []
            for addr in sorted(shared):
                a,b = (np.array(sorted(s[addr])) for s in sides)
                matches = list(pair(a[:,0],b[:,0],tol))
                if matches:
                    counts.append(len(matches))
                    paired.append(np.mean([(a[i,1],b[j,1]) for i,j in matches],axis=0))
            out[cohort][tol] = dict(shared_addresses=len(shared),paired_addresses=len(paired),
                               paired_origins=sum(counts),
                               paired_delta_m=np.mean(paired,axis=0).tolist() if paired else None)
    return out


if __name__ == '__main__':
    with open(sys.argv[2]) as src:
        print(json.dumps(evaluate(load(sys.argv[1]),json.load(src),sys.argv[3:5]),allow_nan=False))

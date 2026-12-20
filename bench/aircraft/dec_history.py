"""Transfer the original holdout study to paired sessions without fitting on them."""
import json
import sys
import numpy as np
from quality_contrast import contrasts
from session_transfer import DAY5, read
from holdout import partition,fit,summarize,load


def stream(paths, route_input=False):
    labels = {}
    i = 0
    for dataset,path in enumerate(paths):
        for row in read(path):
            if dataset:
                row['id'] = str(dataset)+'/'+row['id']
                for field in ('start','end'):
                    row[field] += DAY5
                for p in row['points']:
                    p['timestamp'] += DAY5
            start,end = row['start'],row['end']
            if (end<=DAY5-86400000 or DAY5-86400000<=start<=end<=DAY5
                    or DAY5<=start<=end<=DAY5+86400000):
                i+=1
                labels[i]=dataset
            elif route_input:
                continue
            if route_input:
                row['external'] = bool(dataset)
            print(json.dumps(row,separators=(',',':')))
    if not route_input:
        print(json.dumps(labels),file=sys.stderr)


def study(data,labels):
    result = {}
    for horizon in (30,60,120):
        parts = []
        for f in range(4):
            train,cal,test = partition(data[data[:,5]==horizon],f)
            if any(labels[int(i)] for i in np.unique(np.r_[train[:,1],cal[:,1]])):
                raise ValueError('external training row')
            errors,bounds,_ = fit(train,cal,test)
            parts.append((test,errors,np.tile(bounds,(len(test),1))))
        x,e,b = (np.vstack(v) for v in zip(*parts))
        group = np.array([labels[int(i)] for i in x[:,1]])
        result[horizon] = [summarize(x[group==i],e[group==i],b[group==i]) | contrasts(x[group==i],e[group==i])
                           if np.any(group==i) else None for i in range(max(labels.values())+1)]
    return result


if __name__=='__main__':
    if sys.argv[1] in ('stream','route-input'):
        stream(sys.argv[2:],sys.argv[1]=='route-input')
    else:
        with open(sys.argv[2]) as f:
            labels = {int(k):v for k,v in json.load(f).items()}
        print(json.dumps(study(load(sys.argv[1]),labels),indent=2,allow_nan=False))

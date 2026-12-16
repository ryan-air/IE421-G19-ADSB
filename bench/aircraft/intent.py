"""Out-of-aircraft prediction of retrospective track labels, never ATC intent."""
import json
import sys
import numpy as np
from holdout import features, load, partition


def scores(p, y):
    output = dict(n=len(y),positives=int(y.sum()),brier=float(np.mean((p-y)**2)))
    output['bins'] = []
    for i in range(5):
        mask = np.minimum((5*p).astype(int),4)==i
        if mask.any():
            output['bins'].append([int(mask.sum()),float(p[mask].mean()),float(y[mask].mean())])
    for threshold in [.5,.7,.9]:
        keep = np.maximum(p,1-p)>=threshold
        alert = p>=threshold
        output[str(threshold)] = dict(accepted=int(keep.sum()),alerts=int(alert.sum()),
            correct_alerts=int(y[alert].sum()),correct=int(((p[keep]>=.5)==y[keep]).sum()))
    return output


def classify(x, labels):
    """Use one first eligible history per approach, 60 s or more before end."""
    outputs = []
    for i in range(4):
        train,_,test = partition(x,i)
        if not len(test):
            continue
        if not len(train):
            raise ValueError('no training examples')
        z = features(train)
        y = labels(train)
        guesses = []
        for point in features(test):
            distances = ((point-z)**2).sum(1)
            k = min(len(z),15)
            neighbors = np.argpartition(distances,k-1)[:k]
            guesses.append((y[neighbors].sum()+1)/(k+2))
        outputs.extend(zip(guesses,labels(test),[y.mean()]*len(test)))
    if not outputs:
        raise ValueError('no test examples')
    prob,truth,base = np.array(outputs).T
    return dict(model=scores(prob,truth),prevalence=scores(base,truth))


def evaluate(data, labels):
    x = data[(data[:,5]==60)&np.isin(data[:,3],[1,3])]
    x = x[np.unique(x[:,1],return_index=True)[1]]
    mdw = x[x[:,3]==3]
    code = labels.index('ENDEE.ENDEE8')+1
    return dict(landing_MDW=classify(x,lambda rows:rows[:,3]==3),
                MDW_ENDEE_geometry=classify(mdw,lambda rows:rows[:,4]==code))


if __name__=='__main__':
    with open(sys.argv[2]) as meta:
        print(json.dumps(evaluate(load(sys.argv[1]),json.load(meta)['labels']),indent=2))

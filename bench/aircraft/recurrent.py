"""Small four-step LSTM for ECEF displacement residuals. NumPy only."""
import numpy as np


def forward(seq, w, v):
    h = c = np.zeros((len(seq), v.shape[0]-1))
    steps = []
    for x in seq.transpose(1, 0, 2):
        z = np.column_stack((x, h, np.ones(len(x))))
        gates = z @ w
        i, f, o = np.split(1/(1+np.exp(-np.clip(gates[:, :-h.shape[1]], -60, 60))), 3, axis=1)
        g = np.tanh(gates[:, -h.shape[1]:])
        prev = c
        c = f*c+i*g
        t = np.tanh(c)
        h = o*t
        steps.append((z, i, f, o, g, prev, t))
    last = np.column_stack((h, np.ones(len(h))))
    return last @ v, last, steps


def gradient(seq, y, w, v):
    pred, last, steps = forward(seq, w, v)
    diff = (pred-y)/len(seq)
    dh = diff @ v[:-1].T
    dw = np.zeros_like(w)
    dc = 0
    for z, i, f, o, g, prev, t in reversed(steps):
        dc = dc + dh*o*(1-t*t)
        dgates = np.column_stack((dc*g*i*(1-i), dc*prev*f*(1-f),
                                  dh*t*o*(1-o), dc*i*(1-g*g)))
        dw += z.T @ dgates
        dh = dgates @ w[seq.shape[2]:-1].T
        dc = dc*f
    return dw, last.T @ diff


def predict(train, y, test):
    rng = np.random.default_rng(421)
    w = rng.normal(0, .2, (12, 32))  # three inputs, eight hidden units and bias
    v = rng.normal(0, .1, (9, 3))
    scale = max(1, np.sqrt(np.mean(y*y)))
    m, s = [0, 0], [0, 0]
    step = 0
    for _ in range(4):
        order = rng.permutation(len(y))
        for start in range(0, len(y), 512):
            idx = order[start:start+512]
            step += 1
            grads = gradient(train[idx]/150, y[idx]/scale, w, v)
            for k, (p, grad) in enumerate(zip((w,v), grads)):
                m[k] = .9*m[k]+.1*grad
                s[k] = .999*s[k]+.001*grad**2
                p -= .01*(m[k]/(1-.9**step))/(np.sqrt(s[k]/(1-.999**step))+1e-8)
    return forward(test/150, w, v)[0]*scale

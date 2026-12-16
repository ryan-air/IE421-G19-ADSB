"""Bounded fault injection using a known, valid public example frame."""
import json
from itertools import combinations
from statistics import median
from time import perf_counter_ns
from fields import validate

EXAMPLE = bytes.fromhex('8D40621D58C382D690C8AC2863A7')


def valid(raw):
    state = 0
    for byte in raw:
        for shift in range(7,-1,-1):
            top = state>>23
            state = ((state<<1)&0xffffff) | ((byte>>shift)&1)
            if top:
                state ^= 0xfff409
    return state==0


def trial(raw):
    if len(raw)!=14 or raw[0]>>3 not in (17,18):
        return None
    if valid(raw):
        return raw[4:11]
    candidate = bytearray(raw)
    for i in range(5,112):
        mask = 128>>(i%8)
        candidate[i//8] ^= mask
        if valid(candidate):
            return bytes(candidate[4:11])
        candidate[i//8] ^= mask
    return None


def lookup(raw):
    try:
        me = validate(raw,repair=True)
        return None if me is None else me.to_bytes(7,'big')
    except ValueError:
        return None


def flip(*indices):
    word = int.from_bytes(EXAMPLE,'big')
    for i in indices:
        word ^= 1<<i
    return word.to_bytes(14,'big')


def run(fn):
    times = []
    recovered = 0
    for i in range(107):
        raw = flip(i)
        start = perf_counter_ns()
        result = fn(raw)
        times.append(perf_counter_ns()-start)
        recovered += result == EXAMPLE[4:11]
    accepted = sum(fn(flip(i,j)) is not None for i,j in combinations(range(107),2))
    return dict(recovered=recovered,accepted_double=accepted,
                median_ns=median(times),p95_ns=sorted(times)[101])


if __name__=='__main__':
    print(json.dumps({fn.__name__:run(fn) for fn in (trial,lookup)},indent=2))

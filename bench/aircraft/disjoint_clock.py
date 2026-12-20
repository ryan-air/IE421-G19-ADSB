"""Cross-receiver timing check using disjoint addresses and unchanged peak rules."""
import json
from pathlib import Path
import sys

from raw_clock import observations, scan
from split_beast import LIMITS

SECOND = 12_000_000
FILE = 1_250_000_000


def series(path):
    halves = [[], []]
    for row in observations(path):
        if row[-1] > .6:
            halves[row[0][-1] & 1].append(row)
    return [[t*(SECOND//10) for t,_,_ in scan(rows)['peaks']] for rows in halves]


def count(left, right):
    # Earliest feasible pair can replace any crossing pair at equal cardinality.
    i = j = n = 0
    while i<len(left) and j<len(right):
        if left[i]+SECOND < right[j]:
            i += 1
        elif right[j]+SECOND < left[i]:
            j += 1
        else:
            i += 1
            j += 1
            n += 1
    return n


def control(left, right, length):
    for seq in (left,right):
        if any(not 0<=t<length for t in seq) or any(a>=b for a,b in zip(seq,seq[1:])):
            raise ValueError('invalid peak sequence')
    rotations = [count(left,sorted((t+length*i//100)%length for t in right))
                 for i in range(1,100)]
    edges = range(FILE,length,FILE)
    return dict(rx1=len(left),rx2=len(right),matched=count(left,right),
                shifted_max=max(rotations),shifted_mean=sum(rotations)/len(rotations),
                boundary=[count(s,edges) for s in (left,right)])


def study(folder):
    for j,(lo,hi) in enumerate(LIMITS):
        if lo%FILE:
            raise ValueError('expected file-aligned partition')
        a,b = [series(folder/f'{j}rx{i}.beast') for i in (1,2)]
        yield [control(a[k],b[1-k],hi-lo) for k in (0,1)]


if __name__=='__main__':
    print(json.dumps(list(study(Path(sys.argv[1]))),indent=2))

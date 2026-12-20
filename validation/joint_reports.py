"""Test simultaneous compatibility of accepted positions and SBS reports."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sys

from identifiability import assign, classify, load_sbs_positions
from sbs_context import interval, MATCH_DEG


def account(fixes, populated, blanks, diagnostics=None):
    fixes = sorted(fixes)
    times = [p[0] for p in fixes]
    edges = []
    for t, x, y, _ in populated:
        lo, hi = interval(times, t-500000000, 500000000)
        edges.append([i for i in range(lo, hi)
                      if abs(fixes[i][1]-x)<MATCH_DEG and abs(fixes[i][2]-y)<MATCH_DEG])
    for t in blanks:
        lo, hi = interval(times, t-50000000, 50000000)
        edges.append(range(lo, hi))
    # Augmentation keeps every previously matched left vertex covered.
    pairs = assign(edges, True)
    filled = sum(j < len(populated) for j in pairs.values())
    reverse = [[] for _ in fixes]
    for j, row in enumerate(edges):
        for i in row:
            reverse[i].append(j)
    if diagnostics is not None:
        for (t,x,y,*source), candidates in zip(fixes, reverse, strict=True):
            if candidates:
                continue
            similar = [s-t for s,a,b,_ in populated
                       if abs(a-x)<MATCH_DEG and abs(b-y)<MATCH_DEG]
            diagnostics.append(dict(
                **(dict(df=source[0], tc=source[1], method=source[2]) if source else {}),
                nearest_blank_ns=min((s-t for s in blanks), key=abs, default=None),
                nearest_populated_ns=min((s-t for s,*_ in populated), key=abs, default=None),
                nearest_similar_ns=min(similar, key=abs, default=None)))
    status = classify(reverse, {j:i for i,j in pairs.items()})
    return Counter(isolated=status['always_unmatched'],
                   exchangeable=status['sometimes_unmatched'], accepted=len(fixes), populated=len(populated), blanks=len(blanks),
                   matched_populated=filled, matched_blank=len(pairs)-filled,
                   unmatched_fixes=len(fixes)-len(pairs), unmatched_reports=len(populated)-filled)


def audit(folder):
    meta = json.loads((folder/'feed.json').read_text())
    if meta['speed'] != 1 or not meta['records'] or meta['records'] != meta['sent']:
        raise ValueError('expected completed 1x run')
    fixes, reports, blanks = (defaultdict(list) for _ in range(3))
    for addr, rows in load_sbs_positions(folder/'sbs.csv', meta).items():
        for row in rows:
            reports[addr,row[3]].append(row)
    with (folder/'sbs.csv').open() as src:
        for line in src:
            p = line.rstrip().split(',')
            if len(p)<19 or p[1]!='MSG' or p[2] not in ('2','3'):
                continue
            if bool(p[15]) != bool(p[16]):
                raise ValueError('partial coordinates')
            if not p[15]:
                blanks[p[5].strip().upper().lstrip('~'),p[2]].append(
                    int(p[0])-meta['t0_wall_ns']+meta['first_rx_ns'])
    with (folder/'frames.jsonl').open() as src:
        for line in src:
            if '"pos"' not in line:
                continue
            r = json.loads(line, parse_float=Decimal)
            tc = r['tc']
            if not (5<=tc<=18 or 20<=tc<=22):
                raise ValueError('unexpected position type')
            fixes[r['icao'].upper(), '2' if tc<=8 else '3'].append(
                (int(r['t']*10**9), *(round(v*10**7)/1e7 for v in r['pos'][:2]),
                 r['df'], tc, r['pos'][2]))
    if not reports or not fixes:
        raise ValueError('empty stream')
    counts = defaultdict(Counter)
    diagnostics = defaultdict(list)
    for k in fixes.keys() | reports.keys() | blanks.keys():
        counts[k[1]].update(account(fixes[k], reports[k], blanks[k], diagnostics[k[1]]))
    return dict(counts, isolated_context=diagnostics)


if __name__ == '__main__':
    print(json.dumps(audit(Path(sys.argv[1])), indent=2))

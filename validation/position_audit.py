"""Reconcile accepted CPR fixes with historical change-only positions. No gate changes."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'bench/aircraft'), str(ROOT/'bench/legacy')]
from report_index import Reports
from compare_positions import load_sbs_positions
from feed import events


def reconcile(fixes, updates, sbs):
    pools = {address: Reports(rows) for address, rows in sbs.items()}
    emitted = Counter()
    matched = 0
    for row in updates:
        if not row.get('update_mask', 0) & 1:
            continue
        addr = f"{row['icao']:06X}"
        t, x, y = row['event_ts_ns'], row['lat_e7'], row['lon_e7']
        emitted[addr, t, x, y] += 1
        if addr in pools and pools[addr].consume(t, x/1e7, y/1e7, None):
            matched += 1

    remaining = defaultdict(list)
    for addr, pool in pools.items():
        for item in pool.live.values():
            remaining[addr,item[3]].append(item)
    residual = {k: Reports(v) for k,v in remaining.items()}
    result = Counter()
    result['primary_matches'] = matched
    result['primary_positions'] = sum(emitted.values())
    result['sbs_only'] = sum(map(len,remaining.values()))
    # Independent diagnostic pools do not mutate the historical first-fit result.
    by_type = defaultdict(list)
    for addr, rows in sbs.items():
        for row in rows:
            by_type[addr,row[3]].append(row)
    timed = {key: Reports(rows) for key, rows in by_type.items()}
    first = {key: min(r[0] for r in rows) for key,rows in by_type.items()}
    previous = {}
    for frame in fixes:
        addr = frame['icao'].upper()
        t = int(frame['t']*10**9)
        x,y = (int(round(c*10**7)) for c in frame['pos'][:2])
        prior = previous.get(addr)
        previous[addr] = (x,y)
        result['accepted'] += 1
        kind = '2' if 5 <= frame['tc'] <= 8 else '3'
        pool = timed.get((addr,kind))
        associated = pool and pool.consume(t, x/1e7, y/1e7, 1_000_000_000)
        if associated:
            result['timed_all_fixes_matched'] += 1
        else:
            result['timed_extra_msg'+kind] += 1
            result['timed_extra_'+frame['pos'][2]] += 1
            start = first.get((addr,kind))
            if start is None:
                result['timed_extra_no_sbs_for_address_and_type'] += 1
            elif t + 1_000_000_000 < start:
                result['timed_extra_before_first_sbs_by_over_1s'] += 1
            else:
                result['timed_extra_other'] += 1
        if emitted[addr,t,x,y]:
            emitted[addr,t,x,y] -= 1
            continue
        if prior != (x,y):
            result['unexplained_no_change_flag'] += 1
            continue
        if associated:
            result['timed_all_fixes_matched_unchanged'] += 1
        result['unchanged_msg'+kind] += 1
        pool = residual.get((addr,kind))
        if pool and pool.consume(t, x/1e7, y/1e7, 1_000_000_000):
            result['nearby_sbs_only_msg'+kind] += 1
    result['emitted_without_fix'] = sum(emitted.values())
    result['sbs_only_without_nearby_unchanged_fix'] = sum(len(p.live) for p in residual.values())
    return dict(result)


def audit(directory):
    meta = json.loads((directory/'feed.json').read_text())
    rows = load_sbs_positions(directory/'sbs.csv',meta)
    if not rows:
        raise ValueError('missing SBS positions')
    with (directory/'frames.jsonl').open() as data:
        fixes = (json.loads(line,parse_float=Decimal) for line in data if '"pos"' in line)
        report = reconcile(fixes,events(directory/'new.bin',True),rows)
        if not report.get('accepted') or not report['primary_positions']:
            raise ValueError('missing decoded fixes or emitted positions')
        return report


if __name__ == '__main__':
    print(json.dumps(audit(Path(sys.argv[1])),indent=2))

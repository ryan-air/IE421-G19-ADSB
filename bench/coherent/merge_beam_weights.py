"""Publish measured weighted decodes and retain the original equal-weight RF measurements."""
import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
import hashlib
import json
from pathlib import Path

from track_pass import CLOCK


def compare_window(windows, ratios):
    """Match the same DF17 payload and RX1-clock tick across the two experiments."""
    by_payload = defaultdict(list)
    events = []
    for window, ratio in zip(windows, ratios, strict=True):
        matched = set()
        for e in window['events']:
            ticks = by_payload[e['payload']]
            lower = bisect_left(ticks, (e['tick'] - 2400, -1))
            upper = bisect_right(ticks, (e['tick'] + 2400, len(events)))
            if upper - lower > 1:
                raise ValueError('ambiguous cross-weight payload match')
            if upper == lower:
                key = len(events)
                ticks.insert(lower, (e['tick'], key))
                events.append({k: e[k] for k in ('tick','payload','rx1','rx2','equal')})
                events[-1].update(paths=[], matlabPaths=[], matlabSingles=[], matlabEqual=False)
            else:
                key = ticks[lower][1]
            current = events[key]
            if key in matched or any(current[k] != e[k] for k in ('rx1','rx2','equal')):
                raise ValueError('reference paths or duplicate timestamps differ')
            matched.add(key)
            m = e.get('matlab', {})
            for lane, label in [('rx1Heavy', f'{ratio}:1'), ('rx2Heavy', f'1:{ratio}')]:
                if e[lane]:
                    current['paths'].append(label)
                    if m.get(lane):
                        current['matlabPaths'].append(label)
            for lane in ('rx1','rx2'):
                if m.get(lane) and lane not in current['matlabSingles']:
                    current['matlabSingles'].append(lane)
            current['matlabEqual'] |= bool(m.get('equal'))
        if any((e['rx1'] or e['rx2'] or e['equal']) and i not in matched for i,e in enumerate(events)):
            raise ValueError('reference event missing from weight comparison')
    return sorted(events, key=lambda e: e['tick'])


def summarize(events):
    kept = [e for e in events if e['equal']]
    old_misses = [e for e in events if (e['rx1'] or e['rx2']) and not e['equal']]
    restored = [e for e in old_misses if e['paths']]
    extra = [e for e in events if not (e['rx1'] or e['rx2'] or e['equal'])]
    added = [e for e in extra if e['matlabPaths']]
    return dict(count=len(kept)+len(restored)+len(added), missed=len(old_misses)-len(restored),
                restored=restored, added=added, unconfirmed=len(extra)-len(added))


def publish(report_path, studies, output):
    original = report_path.read_bytes()
    report = json.loads(original)
    ratios = [int(s['heavyRatio']) for s in studies]
    if len(set(ratios)) != len(ratios):
        raise ValueError('duplicate beam weights')
    for s in studies:
        if any(s[k] != report[k] for k in ('inputs','capture','decoderSha256','rx2DelaySamples')):
            raise ValueError('capture, alignment or decoder differs')
    lookups = [{(w['icao'],w['start'],w['end']):w for w in s['windows']} for s in studies]
    for icao, track in report['tracks'].items():
        for row in track['trials']:
            if row['status'] != 'scored':
                continue
            key = (icao, row['start'], row['end'])
            events = compare_window([lookup[key] for lookup in lookups], ratios)
            equal_adds = {(e['tick'],e['payload']) for e in events if e['equal'] and not (e['rx1'] or e['rx2'])}
            if (equal_adds != {(e['tick'],e['payload']) for e in row['additions']}
                or sum(e['equal'] for e in events) != row['beam']
                or sum(e['rx1'] or e['rx2'] for e in events) != row['union']
                or any(not row['start']*CLOCK <= e['tick'] < row['end']*CLOCK for e in events)):
                raise ValueError('report and full-window decodes disagree')
            row['weighted'] = summarize(events)
    report['weightedAmplitudeRatios'] = ratios
    body = (json.dumps(report, indent=2, allow_nan=False, ensure_ascii=True) + '\n').encode()
    rf = report_path.with_name(report_path.stem+'-rf.jsonl')
    header, samples = rf.read_bytes().split(b'\n',1)
    metadata = json.loads(header)
    if metadata['reportSha256'] != hashlib.sha256(original).hexdigest():
        raise ValueError('existing per-reply RF measurements belong to another report')
    metadata['reportSha256'] = hashlib.sha256(body).hexdigest()
    output.mkdir(parents=True, exist_ok=True)
    (output/report_path.name).write_bytes(body)
    (output/rf.name).write_bytes(json.dumps(metadata,separators=(',',':')).encode() + b'\n' + samples)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    parser.add_argument('output_dir', type=Path)
    parser.add_argument('checked_studies', type=Path, nargs='+')
    args = parser.parse_args()
    publish(args.report, [json.loads(p.read_bytes()) for p in args.checked_studies], args.output_dir)

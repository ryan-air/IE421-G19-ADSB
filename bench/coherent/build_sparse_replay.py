"""Package newly qualified windows from a checked track_phase.py --sparse-pilots report."""
import argparse
import json
import math
from pathlib import Path
import tempfile

import numpy as np

from track_pass import (CLOCK, RATE, complex_samples, frames, indexed, near, noise_power,
                        run, sha, tracks_from_union, trial_beast, union, write_beast)


def clip_events(singles, keys, start, end):
    interval = [e for e in singles if start <= e[0] < end]
    if not interval:
        raise ValueError('no RX1 frames in replay interval')
    # Bracket sparse aircraft with real RX1 timestamps so the full score plays out.
    return union(interval[:1], [e for e in interval if e[1][2:8] in keys], interval[-1:])


def build(paths, study, tools, report_file, replay_file, work):
    demod = tools / 'adsb-demod'
    if [sha(path) for path in paths] != study['inputs'] or sha(demod) != study['decoderSha256']:
        raise ValueError('IQ or decoder differs from checked study')
    singles = []
    raw = [np.memmap(p, dtype='<i2', mode='r').reshape(-1, 2) for p in paths]
    for path in paths:
        beast = work / 'single.beast'
        run(demod, path, '--format', 'sc16q11', '--rate', str(RATE), '--weak-bits', '0', '--beast', beast)
        singles.append(frames(beast))
    delay = study['rx2DelaySamples']
    aligned = [(t - delay * 5, p, s) for t, p, s in singles[1]]
    fixes, names = tracks_from_union(tools, work, union(singles[0], aligned), names_before=104.167)
    report = {k: study[k] for k in ('capture', 'rate', 'inputs', 'decoderSha256', 'rx2DelaySamples',
                                    'timingAnchors', 'crosscheck')}
    report['tracks'] = {}
    for key, track in study['tracks'].items():
        trials = []
        for row in track['trials']:
            if row['status'] != 'scored' or row['originalEligibleSeconds'] == 6:
                continue
            start, end = row['start'], row['end']
            begin, stop = start * RATE - RATE // 50, end * RATE + RATE // 50
            floors = [noise_power(complex_samples(ch, (start-1)*RATE, start*RATE)[::8]) for ch in raw]
            a, b = [complex_samples(ch, begin + shift, stop + shift) for ch, shift in zip(raw, (0, delay))]
            magnitude = .01 * np.hypot(abs(a)/math.sqrt(floors[0]), abs(b)/math.sqrt(floors[1])) / math.sqrt(2)
            mag = union(trial_beast(demod, work, magnitude, begin * 5))
            lookup = indexed(mag)
            for event in row['additions']:
                if 'matlab' not in event or 'windowedSingle' not in event:
                    raise ValueError('independent checks missing')
                event['alsoMagnitude'] = near(lookup, (event['tick'], event['payload'], 0), 2400)
            compact = {k: v for k, v in row.items() if k != 'baseline'}
            compact['magnitude'] = sum(start*CLOCK <= t < end*CLOCK and p[2:8] == key for t, p, _ in mag)
            trials.append(compact)
        if trials:
            report['tracks'][key] = dict(callsign=names.get(key) or key, fixes=fixes[key], trials=trials)
    rows = [row for track in report['tracks'].values() for row in track['trials']]
    if not rows:
        raise ValueError('no newly qualified windows')
    start = (min(r['start'] for r in rows) - 4) * CLOCK
    end = (max(r['end'] for r in rows) + 1) * CLOCK
    clip = clip_events(singles[0], report['tracks'], start, end)
    beast = work / 'clip.beast'
    write_beast(beast, clip)
    run(tools / 'adsb-beast-import', beast, '-o', replay_file)
    report_file.write_text(json.dumps(report, allow_nan=False, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('rx1', 'rx2', 'checked', 'tools', 'report', 'replay'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        build((args.rx1, args.rx2), json.loads(args.checked.read_text()), args.tools.resolve(),
              args.report, args.replay, Path(temp))

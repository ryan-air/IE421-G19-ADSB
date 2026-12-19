"""Replay frozen phase fits with equal, RX1-heavy, and RX2-heavy coherent sums."""
import argparse
import json
from pathlib import Path
import tempfile

import numpy as np

from track_pass import CLOCK, RATE, complex_samples, frames, indexed, near, noise_power, run, sha, trial_beast, union
from track_phase import tracked_window

def compare(paths, previous, demod, work, ratio=4.):
    if not np.isfinite(ratio) or ratio <= 1:
        raise ValueError('heavy-channel amplitude ratio must exceed one')
    weights = {'equal': 1., 'rx1Heavy': 1. / ratio, 'rx2Heavy': ratio}
    if previous['decoderSha256'] != sha(demod) or previous['inputs'] != [sha(p) for p in paths]:
        raise ValueError('raw IQ or decoder differs from reference')
    delay = previous['rx2DelaySamples']
    raw = [np.memmap(p, dtype='<i2', mode='r').reshape(-1, 2) for p in paths]
    single = []
    for path, shift in zip(paths, (0, delay * 5)):
        output = work / 'single.beast'
        run(demod, path, '--format', 'sc16q11', '--rate', str(RATE), '--weak-bits', '0', '--beast', output)
        single.append(union(frames(output, -shift)))
    baseline = union(*single)
    single_indices = [indexed(stream) for stream in single]
    full = indexed(baseline)
    result = {k: previous[k] for k in ('capture', 'inputs', 'decoderSha256', 'rx2DelaySamples')}
    result['heavyRatio'] = ratio
    result['windows'] = []
    for key, track in previous['tracks'].items():
        for row in track['trials']:
            if row['status'] != 'scored':
                continue
            start, end = row['start'], row['end']
            floors = [noise_power(complex_samples(ch, (start-1)*RATE, start*RATE)[::8]) for ch in raw]
            base = [e for e in baseline if e[1][2:8] == key and start*CLOCK <= e[0] < end*CLOCK]
            paths_found = {}
            for name, amplitude in weights.items():
                samples, origin = tracked_window(raw, row, delay, floors, amplitude)
                detected = trial_beast(demod, work, samples, origin)
                del samples
                paths_found[name] = union(e for e in detected if e[1][2:8] == key and start*CLOCK <= e[0] < end*CLOCK)
            lookups = {name: indexed(stream) for name, stream in paths_found.items()}
            additions = union(*(stream for stream in paths_found.values()), tolerance=2400)
            events = sorted(base + [e for e in additions if not near(full, e, 2400)])
            evidence = [dict(tick=e[0], payload=e[1],
                             rx1=near(single_indices[0], e), rx2=near(single_indices[1], e),
                             **{name: near(index, e, 2400) for name, index in lookups.items()}) for e in events]
            for name, stream in paths_found.items():
                if sum(rec[name] for rec in evidence) != len(stream):
                    raise ValueError(f'ambiguous timestamp match in {key} {start} {name}')
            # Published pass reports retain exact additions and all window counts.
            # Detailed phase studies also retain the identity of every missed baseline reply.
            added = {(e['tick'], e['payload']) for e in evidence if e['equal'] and not (e['rx1'] or e['rx2'])}
            if (added != {(e['tick'], e['payload']) for e in row['additions']}
                    or len(base) != row['union'] or len(paths_found['equal']) != row['beam']
                    or sum(e['rx1'] for e in evidence) != row['rx1']
                    or sum(e['rx2'] for e in evidence) != row['rx2']):
                raise ValueError(f'original receiver/beam evidence differs in {key} {start}')
            if 'baseline' in row:
                ref = {(e['tick'], e['payload']): (e['rx1'], e['rx2'], e['beam']) for e in row['baseline']}
                actual = {(e['tick'], e['payload']): (e['rx1'], e['rx2'], e['equal'])
                          for e in evidence if e['rx1'] or e['rx2']}
                if ref != actual:
                    raise ValueError(f'original per-reply evidence differs in {key} {start}')
            result['windows'].append(dict(icao=key, start=start, end=end, events=evidence))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('rx1', 'rx2', 'reference', 'demod', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--ratio', type=float, default=4.)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        result = compare((args.rx1, args.rx2), json.loads(args.reference.read_text()), args.demod.resolve(), Path(work), args.ratio)
    args.output.write_text(json.dumps(result, separators=(',', ':'), allow_nan=False) + '\n')

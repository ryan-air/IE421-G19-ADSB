"""Cross-check weighted-beam candidates on time-cued IQ with the independent MATLAB receiver."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from check_track_pass import matlab_string
from track_pass import RATE, coherent, complex_samples, frames, indexed, near, noise_power, sha
from track_phase import phase_radians


def verify(paths, reference, study, matlab, work):
    if (any(reference[k] != study[k] for k in ('inputs', 'capture', 'decoderSha256', 'rx2DelaySamples'))
            or [sha(p) for p in paths] != study['inputs']):
        raise ValueError('IQ hashes differ from experiment')
    raw = [np.memmap(path, dtype='<i2', mode='r').reshape(-1, 2) for path in paths]
    delay = study['rx2DelaySamples']
    ratio = study['heavyRatio']
    names = ('rx1', 'rx2', 'equal', 'rx1Heavy', 'rx2Heavy')
    keys = []
    with ExitStack() as stack:
        files = [stack.enter_context((work/(name+'.sigmf-data')).open('wb')) for name in names]
        for window in study['windows']:
            track = reference['tracks'][window['icao']]
            start = window['start']
            row = next(r for r in track['trials'] if r['start'] == start)
            floors = [noise_power(complex_samples(ch,(start-1)*RATE,start*RATE)[::8]) for ch in raw]
            for e in window['events']:
                if (e['rx1'] or e['rx2']) and e['equal']:
                    continue
                base = e['tick']//5 - 1024
                a, b = [complex_samples(ch, base+shift, base+shift+4096) for ch, shift in zip(raw, (0, delay))]
                phase = phase_radians(row, np.arange(base, base+4096))
                signals = (a, b, *(.01*coherent(a,b,*floors,phase,w) for w in (1., 1./ratio, ratio)))
                for x, output in zip(signals, files):
                    x.astype('<c8').tofile(output)
                keys.append((e, len(keys)*4096*5 + e['tick']-base*5))
    if not keys:
        return
    receiver = Path(__file__).resolve().parents[1] / 'matlab'
    jobs = [f'addpath({matlab_string(receiver)})']
    meta = {'global': {'core:datatype':'cf32_le', 'core:sample_rate':RATE, 'core:num_channels':1},
            'captures': [{'core:sample_start':0}], 'annotations': []}
    for name in names:
        src, out = work/(name+'.sigmf-meta'), work/(name+'.beast')
        src.write_text(json.dumps(meta))
        jobs.append(f'decodeSigmf({matlab_string(src)},{matlab_string(out)},'
                    "preambleStudyReceiver('soft',true,0.75,'sequence',true,false))")
    subprocess.run([matlab, '-batch', ';'.join(jobs)], check=True)
    for name in names:
        lookup = indexed(frames(work/(name+'.beast')))
        for e, tick in keys:
            e.setdefault('matlab', {})[name] = near(lookup, (tick, e['payload'], 0))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('rx1', 'rx2', 'reference', 'study', 'matlab', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    study = json.loads(args.study.read_text())
    with tempfile.TemporaryDirectory() as work:
        verify((args.rx1, args.rx2), json.loads(args.reference.read_text()), study, args.matlab, Path(work))
    args.output.write_text(json.dumps(study, separators=(',', ':'), allow_nan=False) + '\n')

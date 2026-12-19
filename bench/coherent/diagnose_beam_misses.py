"""Explain missed or beam-only DF17 replies using the archived IQ and frozen phase fit."""
import argparse
from bisect import bisect_left
import csv
import json
from pathlib import Path
import tempfile

import numpy as np

from track_pass import CLOCK, RATE, beast_frames, coherent, complex_samples, noise_power, run, sha
from track_phase import payload_phase, phase_radians


def overlapping(stream, ticks, event):
    tick, payload = event['tick'], event['payload']
    first, last = bisect_left(ticks, tick-1440), bisect_left(ticks, tick+1440)
    return ' '.join(f'{t-tick}:{p}' for t,p in stream[first:last]
                    if p != payload and t + (120 if len(p) == 28 else 64) * 12 > tick)


def bit_errors(iq, centers, bits):
    axis = np.arange(len(iq))
    magnitude = abs(iq)
    counts = []
    for offset in np.arange(-1., 1.01, .2):
        early = np.interp(centers+offset, axis, magnitude)
        late = np.interp(centers+offset+1.2, axis, magnitude)
        counts.append(np.count_nonzero((early > late) != bits))
    return min(counts)


def diagnose(paths, report, icao, demod, output, work):
    if report['inputs'] != [sha(p) for p in paths] or report['decoderSha256'] != sha(demod):
        raise ValueError('IQ or decoder differs from experiment')
    streams = []
    for path in paths:
        beast = work / 'single.beast'
        run(demod, path, '--format', 'sc16q11', '--rate', str(RATE), '--weak-bits', '0', '--beast', beast)
        pairs = sorted((t,p) for t,p,_ in beast_frames(beast.read_bytes()))
        streams.append((pairs, [t for t,_ in pairs]))
    delay = report['rx2DelaySamples']
    raw = [np.memmap(p, dtype='<i2', mode='r').reshape(-1,2) for p in paths]
    out = csv.writer(output, lineterminator='\n')
    out.writerow('window_start_s tick df17 original rx1_bit_errors rx2_bit_errors equal_bit_errors rx2_heavy_bit_errors gated_phase_error_deg rx1_overlap rx2_overlap'.split())
    for row in report['tracks'][icao]['trials']:
        if row['status'] != 'scored':
            continue
        start = row['start']
        floors = [noise_power(complex_samples(ch,(start-1)*RATE,start*RATE)[::8]) for ch in raw]
        misses = [(e,'miss') for e in row['baseline'] if not e['beam']]
        for e, kind in misses + [(e,'addition') for e in row['additions']]:
            tick = e['tick']
            sample = tick / (CLOCK/RATE)
            begin = int(sample)-4
            a,b = [complex_samples(ch,begin+shift,begin+310+shift) for ch,shift in zip(raw,(0,delay))]
            phase = phase_radians(row, np.arange(begin,begin+310))
            bits = np.unpackbits(np.frombuffer(bytes.fromhex(e['payload']), dtype='u1'))
            centers = sample-begin + (8.25+np.arange(112))*2.4
            signals = (a, b, coherent(a,b,*floors,phase), coherent(a,b,*floors,phase,4.))
            errors = [bit_errors(x,centers,bits) for x in signals]
            measured = payload_phase(raw, (tick,e['payload'],0), delay)
            phase_error = ''
            if measured is not None:
                delta = measured - phase_radians(row, round(sample))
                phase_error = round(float(np.rad2deg(np.angle(np.exp(1j*delta)))), 2)
            overlaps = [overlapping(*stream, dict(tick=tick+shift, payload=e['payload']))
                        for stream, shift in zip(streams,(0,delay*5))]
            out.writerow([start,tick,e['payload'],kind,*errors,phase_error,*overlaps])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('rx1','rx2','reference','demod','output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--icao', required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work, args.output.open('w', newline='') as output:
        diagnose((args.rx1,args.rx2), json.loads(args.reference.read_text()), args.icao,
                 args.demod.resolve(), output, Path(work))

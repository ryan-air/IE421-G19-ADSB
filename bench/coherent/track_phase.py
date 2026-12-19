"""Score causal, one-second phase predictions on the archived paired 2.4 MS/s IQ."""
import argparse
import json
import math
from pathlib import Path
import tempfile

import numpy as np

from track_pass import (CLOCK, RATE, START, TRIALS, WINDOW, calibrate, coherent, complex_samples,
                        frames, indexed, near, noise_power, phase_measurement, pulse_check, run,
                        sha, trial_beast, union)


def fit_second(raw, shared, second, delay, floors):
    times, phases = [], []
    for tick, _, _ in shared:
        if not (second - 3) * CLOCK <= tick < (second - .001) * CLOCK:
            continue
        sample = round(tick / 5)
        bursts = [complex_samples(ch, sample + offset, sample + offset + 288)
                  for ch, offset in zip(raw, (0, delay))]
        measurement = phase_measurement(*bursts, *floors)
        if measurement:
            times.append(tick / CLOCK - second)
            phases.append(measurement[0])
    concentration = abs(np.mean(np.exp(1j * np.array(phases)))) if phases else 0.
    fit = dict(second=second, pilots=len(times), concentration=round(float(concentration), 6))
    if len(times) >= 3 and concentration >= .6 and times[-1] > times[0]:
        rate, phase = np.polyfit(times, np.unwrap(phases), 1)
        fit.update(phaseRad=float(phase), rateRadPerSec=float(rate))
    return fit


def phase_radians(row, sample_numbers):
    """RX2-minus-RX1 phase at each RX1 sample; extend edge fits only into decoder guards."""
    if 'phaseFits' not in row:
        return -math.radians(row['rx2AppliedDeg'])
    fits = row['phaseFits']
    elapsed = np.asarray(sample_numbers) / RATE - row['start']
    which = np.clip(np.floor(elapsed).astype(int), 0, len(fits) - 1)
    return (np.array([f['phaseRad'] for f in fits])[which] +
            np.array([f['rateRadPerSec'] for f in fits])[which] * (elapsed - which))


def tracked_window(raw, row, delay, floors):
    guard = RATE // 50
    begin, stop = row['start'] * RATE - guard, row['end'] * RATE + guard
    output = np.empty(stop - begin, dtype='<c8')
    # Bound memory while generating exactly the same phase law used for burst cross-checks.
    for first in range(begin, stop, RATE // 4):
        last = min(stop, first + RATE // 4)
        a = complex_samples(raw[0], first, last)
        b = complex_samples(raw[1], first + delay, last + delay)
        output[first-begin:last-begin] = .01 * coherent(
            a, b, *floors, phase_radians(row, np.arange(first, last)))
    return output, begin * 5


def evaluate(paths, demod, targets, label, work):
    if paths[0].stat().st_size % 4 or paths[0].stat().st_size != paths[1].stat().st_size:
        raise ValueError('expected matched RX1/RX2 files containing whole sc16q11 samples')
    raw = [np.memmap(p, dtype='<i2', mode='r').reshape(-1, 2) for p in paths]
    if len(raw[0]) < 97 * RATE:
        raise ValueError('need at least 97 seconds of equal-length sc16q11 data')
    singles = []
    for i, path in enumerate(paths):
        out = work / f'rx{i+1}.beast'
        run(demod, path, '--format', 'sc16q11', '--rate', str(RATE), '--weak-bits', '0', '--beast', out)
        singles.append(union(frames(out)))
    second = indexed(singles[1])
    shared = [e for e in singles[0] if near(second, e)]
    offsets = [min(second[p], key=lambda tick: abs(tick-t))-t for t,p,_ in shared if t < START*CLOCK]
    if len(offsets) < 20 or np.percentile(abs(np.array(offsets) - np.median(offsets)), 95) > 5:
        raise ValueError('unstable sample alignment')
    delay = round(float(np.median(offsets)) / 5)
    # Compare every path on the RX1 sample clock.
    aligned = [singles[0], [(t-delay*5,p,s) for t,p,s in singles[1]]]
    full = union(*aligned)
    indices = [indexed(stream) for stream in aligned]
    all_baseline = indexed(full)
    report = dict(capture=label, inputs=[sha(p) for p in paths], decoderSha256=sha(demod),
                  rate=RATE, rx2DelaySamples=delay, timingAnchors=len(offsets), tracks={})
    for key in targets:
        pilots = [e for e in shared if e[1][2:8] == key]
        trials = []
        report['tracks'][key] = dict(trials=trials)
        for start in range(START, START + TRIALS*WINDOW, WINDOW):
            end = start + WINDOW
            floors = [noise_power(complex_samples(ch, (start-1)*RATE, start*RATE)[::8]) for ch in raw]
            count, concentration, _ = calibrate(raw, pilots, start, delay, floors)
            base = [e for e in full if e[1][2:8] == key and start*CLOCK <= e[0] < end*CLOCK]
            fits = [fit_second(raw, pilots, sec, delay, floors) for sec in range(start, end)]
            row = dict(start=start, end=end, fixedPilots=count, fixedConcentration=round(concentration, 3),
                       phaseFits=fits, union=len(base), status='insufficient phase calibration')
            trials.append(row)
            if not all('phaseRad' in fit for fit in fits):
                continue
            beam, origin = tracked_window(raw, row, delay, floors)
            detected = union(e for e in trial_beast(demod, work, beam, origin) if e[1][2:8] == key)
            beam_index = indexed(detected)
            seen = [dict(tick=e[0], payload=e[1], rx1=near(indices[0], e), rx2=near(indices[1], e),
                         beam=near(beam_index, e, 2400)) for e in base]
            additions = []
            for event in detected:
                tick, payload, _ = event
                if start*CLOCK <= tick < end*CLOCK and not near(all_baseline, event, 2400):
                    additions.append(dict(tick=tick, payload=payload,
                                          pulseCheck=pulse_check(beam, tick-origin, payload)))
            beam_count = sum(start*CLOCK <= t < end*CLOCK for t, _, _ in detected)
            missed = sum(not r['beam'] for r in seen)
            if beam_count != len(base) - missed + len(additions):
                raise ValueError(f'ambiguous match or window edge at {key} {start}s')
            row.update(status='scored', rx1=sum(r['rx1'] for r in seen), rx2=sum(r['rx2'] for r in seen),
                       beam=beam_count, missedByBeam=missed, baseline=seen, additions=additions)
        print(label,key,sum(r['status']=='scored' for r in trials),'scored',flush=True)
    return report


def update_reference(reference, study, paths, demod, work):
    """Attach tracking to the two measured passes after reproducing the frozen controls."""
    for key in ['inputs', 'decoderSha256', 'rx2DelaySamples', 'rate', 'timingAnchors']:
        if reference[key] != study[key]:
            raise ValueError(f'{key} differs from the original experiment')
    raw = [np.memmap(p, dtype='<i2', mode='r').reshape(-1, 2) for p in paths]
    delay = study['rx2DelaySamples']
    for key, track in study['tracks'].items():
        old_rows = reference['tracks'][key]['trials']
        for row, old in zip(track['trials'], old_rows, strict=True):
            if ((row['start'], row['end'], row['union'], row['fixedPilots'], row['fixedConcentration'])
                    != (old['start'], old['end'], old['union'], old['pilots'], old['phaseConcentration'])):
                raise ValueError(f'baseline differs for {key} at {row["start"]} s')
            if row['status'] != 'scored' or old.get('fixedStatus', old['status']) == 'scored':
                continue
            if (row['rx1'], row['rx2']) != (old['rx1'], old['rx2']):
                raise ValueError('individual decode counts differ')
            start, end = row['start'], row['end']
            begin, stop = start*RATE - RATE//50, end*RATE + RATE//50
            floors = [noise_power(complex_samples(ch, (start-1)*RATE, start*RATE)[::8]) for ch in raw]
            a, b = [complex_samples(ch, begin + offset, stop + offset)
                    for ch, offset in zip(raw, (0, delay))]
            magnitude = .01*np.hypot(abs(a)/math.sqrt(floors[0]), abs(b)/math.sqrt(floors[1]))/math.sqrt(2)
            mag = union(trial_beast(demod, work, magnitude, begin*5))
            if sum(start*CLOCK <= t < end*CLOCK and p[2:8] == key for t,p,_ in mag) != old['magnitude']:
                raise ValueError('magnitude control differs')
            mag_index = indexed(mag)
            for event in row['additions']:
                event['alsoMagnitude'] = near(mag_index, (event['tick'], event['payload'], 0), 2400)
            old['fixedStatus'] = old.get('fixedStatus', old['status'])
            for field in ['phaseFits', 'status', 'beam', 'additions', 'missedByBeam']:
                old[field] = row[field]
    return reference


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['rx1','rx2','demod','output']:
        parser.add_argument(name, type=Path)
    parser.add_argument('--capture', required=True)
    parser.add_argument('--tracks', nargs='+', default=['A082AC','A50192'])
    parser.add_argument('--reference', type=Path, help='original fixed-phase report to verify and update')
    parser.add_argument('--replay-output', type=Path, help='write the merged report for the replay')
    args = parser.parse_args()
    if bool(args.reference) != bool(args.replay_output):
        parser.error('--reference and --replay-output must be used together')
    with tempfile.TemporaryDirectory() as tmp:
        result = evaluate([args.rx1,args.rx2],args.demod.resolve(),args.tracks,args.capture,Path(tmp))
        if args.reference:
            merged = update_reference(json.loads(args.reference.read_text()), result, [args.rx1,args.rx2],
                                      args.demod.resolve(), Path(tmp))
            args.replay_output.write_text(json.dumps(merged, indent=2, allow_nan=False)+'\n')
    args.output.write_text(json.dumps(result, separators=(',', ':'), allow_nan=False)+'\n')

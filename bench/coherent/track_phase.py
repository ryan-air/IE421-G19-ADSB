"""Score causal, one-second phase predictions on the archived paired 2.4 MS/s IQ."""
import argparse
import json
import math
from pathlib import Path
import tempfile

import numpy as np

from track_pass import (CLOCK, RATE, START, WINDOW, calibrate, coherent, complex_samples,
                        frames, indexed, near, noise_power, phase_measurement, pulse_check, run,
                        sha, trial_beast, trial_starts, union)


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


def payload_phase(raw, event, delay):
    """Use the decoded DF17 bits to separate the target's pulses from unrelated bursts."""
    tick, payload, _ = event
    bits = np.unpackbits(np.frombuffer(bytes.fromhex(payload), dtype=np.uint8))
    polarity = 2. * bits - 1.
    sample = tick / (CLOCK / RATE)
    base = int(sample) - 3
    if base + min(0, delay) < 0 or base + max(0, delay) + 300 > len(raw[0]):
        return None
    iq = [complex_samples(ch, base + shift, base + shift + 300)
          for ch, shift in zip(raw, (0, delay))]
    centers = sample - base + (8.25 + np.arange(112)) * (RATE / 1e6)
    axis = np.arange(300)
    best = None
    for offset in (-1., -.5, 0., .5, 1.):
        means, ratios = [], []
        for channel in iq:
            diff = polarity * (np.interp(centers + offset, axis, channel) -
                               np.interp(centers + offset + 1.2, axis, channel))
            groups = diff.reshape(14, 8).mean(axis=1)
            means.append(groups)
            power = np.mean(abs(diff)**2)
            ratios.append(8 * np.mean(abs(groups)**2) / power if power else 0.)
        # Noise has expected ratio one. Require the decoded pattern on both inputs.
        weight = min(ratios)
        if weight >= 2 and (best is None or weight > best[0]):
            best = (weight, *means)
    if best is None:
        return None
    _, a, b = best
    products = b * a.conj()
    z = products.sum()
    coherence = abs(z) / np.sqrt(np.vdot(a, a).real * np.vdot(b, b).real)
    split_error = abs(np.angle(products[:7].sum() * products[7:].sum().conj()))
    if coherence >= .65 and split_error <= .35:
        return float(np.angle(z))
    return None


def payload_fit(observations, second):
    pilots = [(tick / CLOCK - second, angle) for tick, angle in observations
              if (second - 3) * CLOCK <= tick < (second - .001) * CLOCK]
    if len(pilots) < 3:
        return None
    times, angles = np.array(pilots).T
    concentration = abs(np.mean(np.exp(1j * angles)))
    if concentration < .6 or times[-1] == times[0]:
        return None
    rate, phase = np.polyfit(times, np.unwrap(angles), 1)
    return dict(second=second, pilots=len(times), concentration=float(concentration),
                phaseRad=float(phase), rateRadPerSec=float(rate), method='payload-pilots')


def sparse_fit(raw, candidates, second, delay, floors):
    """Fit earlier union-timed bursts and test the extrapolation on two later pilots."""
    times, phases = [], []
    for tick, _, _ in candidates:
        if (second - 6) * CLOCK <= tick < (second - .001) * CLOCK:
            sample = round(tick / 5)
            bursts = [complex_samples(ch, sample + shift, sample + shift + 288)
                      for ch, shift in zip(raw, (0, delay))]
            measurement = phase_measurement(*bursts, *floors)
            if measurement:
                times.append(tick / CLOCK - second)
                phases.append(measurement[0])
    if len(times) < 5 or times[-1] < -1.5 or times[-3] - times[0] < 1:
        return None
    times = np.array(times)
    phases = np.unwrap(phases)
    rate, phase = np.polyfit(times[:-2], phases[:-2], 1)
    error = np.angle(np.exp(1j * (phases - (phase + rate * times))))
    if np.max(abs(error[-2:])) > np.deg2rad(30) or np.sqrt(np.mean(error[:-2]**2)) > np.deg2rad(20):
        return None
    # Keep the tested predictor. The last two observations are checks, not fit inputs.
    return dict(second=second, pilots=len(times), phaseRad=float(phase), rateRadPerSec=float(rate),
                method='union-validated', checkMaxDeg=float(np.rad2deg(np.max(abs(error[-2:])))))


def phase_radians(row, sample_numbers):
    """RX2-minus-RX1 phase at each RX1 sample; extend edge fits only into decoder guards."""
    if 'phaseFits' not in row:
        return -math.radians(row['rx2AppliedDeg'])
    fits = row['phaseFits']
    elapsed = np.asarray(sample_numbers) / RATE - row['start']
    which = np.clip(np.floor(elapsed).astype(int), 0, len(fits) - 1)
    return (np.array([f['phaseRad'] for f in fits])[which] +
            np.array([f['rateRadPerSec'] for f in fits])[which] * (elapsed - which))


def tracked_window(raw, row, delay, floors, ratio=1.):
    guard = RATE // 50
    begin, stop = row['start'] * RATE - guard, row['end'] * RATE + guard
    output = np.empty(stop - begin, dtype='<c8')
    # Bound memory while generating exactly the same phase law used for burst cross-checks.
    for first in range(begin, stop, RATE // 4):
        last = min(stop, first + RATE // 4)
        a = complex_samples(raw[0], first, last)
        b = complex_samples(raw[1], first + delay, last + delay)
        output[first-begin:last-begin] = .01 * coherent(
            a, b, *floors, phase_radians(row, np.arange(first, last)), ratio)
    return output, begin * 5


def evaluate(paths, demod, targets, label, work, sparse_pilots=False, full_span=False):
    if paths[0].stat().st_size % 4 or paths[0].stat().st_size != paths[1].stat().st_size:
        raise ValueError('expected matched RX1/RX2 files containing whole sc16q11 samples')
    inputs = [sha(p) for p in paths]
    raw = [np.memmap(p, dtype='<i2', mode='r').reshape(-1, 2) for p in paths]
    starts = trial_starts(len(raw[0]), full_span)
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
    report = dict(capture=label, inputs=inputs, decoderSha256=sha(demod),
                  rate=RATE, rx2DelaySamples=delay, timingAnchors=len(offsets), tracks={})
    for key in targets:
        pilots = [e for e in shared if e[1][2:8] == key]
        candidates = [e for e in full if e[1][2:8] == key] if sparse_pilots else []
        observations = []
        for event in candidates:
            angle = payload_phase(raw, event, delay)
            if angle is not None:
                observations.append((event[0], angle))
        trials = []
        report['tracks'][key] = dict(trials=trials)
        for start in starts:
            end = start + WINDOW
            floors = [noise_power(complex_samples(ch, (start-1)*RATE, start*RATE)[::8]) for ch in raw]
            count, concentration, _ = calibrate(raw, pilots, start, delay, floors)
            base = [e for e in full if e[1][2:8] == key and start*CLOCK <= e[0] < end*CLOCK]
            fits = [fit_second(raw, pilots, sec, delay, floors) for sec in range(start, end)]
            original_fits = fits
            if sparse_pilots and not all('phaseRad' in fit for fit in fits):
                fits = [fit if 'phaseRad' in fit else
                        payload_fit(observations, fit['second']) or
                        sparse_fit(raw, candidates, fit['second'], delay, floors) or fit
                        for fit in original_fits]
            row = dict(start=start, end=end, fixedPilots=count, fixedConcentration=round(concentration, 3),
                       phaseFits=fits, union=len(base), status='insufficient phase calibration')
            if sparse_pilots:
                row['originalEligibleSeconds'] = sum('phaseRad' in fit for fit in original_fits)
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
    parser.add_argument('--sparse-pilots', action='store_true', help='use payload-timed pilots and a validated six-second fallback')
    parser.add_argument('--capture', required=True)
    parser.add_argument('--full-span', action='store_true', help='score all complete windows after calibration')
    parser.add_argument('--tracks', nargs='+', default=['A082AC','A50192'])
    parser.add_argument('--reference', type=Path, help='original fixed-phase report to verify and update')
    parser.add_argument('--replay-output', type=Path, help='write the merged report for the replay')
    args = parser.parse_args()
    if bool(args.reference) != bool(args.replay_output):
        parser.error('--reference and --replay-output must be used together')
    with tempfile.TemporaryDirectory() as tmp:
        result = evaluate([args.rx1,args.rx2],args.demod.resolve(),args.tracks,args.capture,Path(tmp),args.sparse_pilots,args.full_span)
        if args.reference:
            merged = update_reference(json.loads(args.reference.read_text()), result, [args.rx1,args.rx2],
                                      args.demod.resolve(), Path(tmp))
            args.replay_output.write_text(json.dumps(merged, indent=2, allow_nan=False)+'\n')
    args.output.write_text(json.dumps(result, separators=(',', ':'), allow_nan=False)+'\n')

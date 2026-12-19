"""Measure channel carrier fits and frame-average SNR on the individual-channel union and saved beam additions."""
import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import tempfile

import numpy as np

from track_phase import phase_radians
from track_pass import (CLOCK, RATE, coherent, complex_samples, frames, indexed, near,
                        noise_power, phase_measurement, run, sha, union)

# SC16Q11 at 2.4 MS/s. 288 complex samples cover an entire long Mode S reply.
BURST = 288
GAP = 19
GUARD = 320


def burst_snr(samples, reference, guard_samples=GUARD, burst_samples=BURST):
    """Return dB above a local complex noise floor, or None for an unreliable guard."""
    guard = samples[:guard_samples]
    power = np.abs(guard) ** 2
    blocks = np.median(power.reshape(4, -1), axis=1) / np.log(2)
    if not np.isfinite(reference) or reference <= 0:
        return None
    if np.any(blocks < reference / 2) or np.any(blocks > 2 * reference):
        return None
    floor = float(np.median(power) / np.log(2))
    if not math.isfinite(floor) or floor <= 0:
        return None
    excess = float(np.mean(abs(samples[-burst_samples:]) ** 2)) / floor - 1
    return round(10 * math.log10(excess), 2) if math.isfinite(excess) and excess > 0 else None


def measure_event(raw, sample, delay, floors, phase, beam_floor):
    pair = [complex_samples(channel, sample + offset - GAP - GUARD, sample + offset + BURST)
            for channel, offset in zip(raw, (0, delay))]
    if any(len(x) != GUARD + GAP + BURST for x in pair):
        raise ValueError("event outside the paired IQ interval")
    snr = [burst_snr(x, floor) for x, floor in zip(pair, floors)]
    beam = coherent(*pair, *floors, phase) if phase is not None else None
    snr.append(burst_snr(beam, beam_floor) if beam is not None else None)
    measured = phase_measurement(*(x[-BURST:] for x in pair), *floors)
    return snr, round(math.degrees(measured[0]), 2) if measured else None


def carrier_fits(carrier, path, output, fmt="sc16q11", rate=RATE):
    """Index finite independent DF17 fits by exact payload and channel-clock tick."""
    run(carrier, path, "--format", fmt, "--rate", str(rate), "--payload", "--out", output)
    fits = defaultdict(list)
    with output.open() as stream:
        for row in csv.DictReader(stream):
            if row["df"] != "17":
                continue
            offset, error, coherence = (float(row[k]) for k in ("freq_hz", "sigma_hz", "coherence"))
            if all(map(math.isfinite, (offset, error, coherence))) and error >= 0:
                tick = round(float(row["sample_pos"]) * CLOCK / rate)
                fits[row["payload"]].append((tick, offset, error, coherence))
    for values in fits.values():
        values.sort()
    return fits


def matched_fit(fits, payload, tick):
    # Same 20-tick neighborhood as the independent decode controls.
    values = fits.get(payload, ())
    first = bisect_left(values, (tick - 20,))
    last = bisect_right(values, (tick + 20, math.inf))
    if last == first + 1:
        _, offset, error, coherence = values[first]
        return dict(offsetHz=offset, fitErrorHz=error, coherence=coherence)
    return None


def measure(paths, report, demod, work, carrier):
    if report["rate"] != RATE or [sha(p) for p in paths] != report["inputs"]:
        raise ValueError("sample rate or IQ hashes differ from the pass report")
    if sha(demod) != report["decoderSha256"]:
        raise ValueError("decoder hash differs from the pass report")
    delay = report["rx2DelaySamples"]
    raw = [np.memmap(path, dtype="<i2", mode="r").reshape(-1, 2) for path in paths]
    singles = []
    fits = []
    for i, path in enumerate(paths):
        file = work / f"rx{i + 1}.beast"
        run(demod, path, "--format", "sc16q11", "--rate", str(RATE), "--weak-bits", "0", "--beast", file)
        singles.append(frames(file))
        fits.append(carrier_fits(carrier, path, work / f"rx{i + 1}.csv"))
    # track_pass scores unshifted individual decode timestamps. Align an RX2-only
    # reply to RX1 sample zero before extracting its IQ and recording the event.
    indices = [indexed(stream) for stream in singles]
    baseline = union(*singles)
    observations = []
    for key, track in report["tracks"].items():
        for row in track["trials"]:
            start, end = row["start"], row["end"]
            events = [e for e in baseline if e[1][2:8] == key and start * CLOCK <= e[0] < end * CLOCK]
            if len(events) != row["union"]:
                raise ValueError(f"single-channel union differs at {key} {start}s")
            labeled = []
            for event in events:
                rx1, rx2 = [near(index, event) for index in indices]
                source = "RX1+RX2" if rx1 and rx2 else "RX1" if rx1 else "RX2"
                tick = event[0] if rx1 else event[0] - delay * (CLOCK // RATE)
                labeled.append((tick, event[1], source))
            labeled.extend((event["tick"], event["payload"], "beam addition") for event in row.get("additions", []))
            prior = [complex_samples(ch, (start - 1) * RATE, start * RATE)[::8] for ch in raw]
            floors = [noise_power(x) for x in prior]
            phase, beam_floor = None, None
            if row["status"] == "scored":
                prior[1] = complex_samples(raw[1], (start - 1) * RATE + delay, start * RATE + delay)[::8]
                if "phaseFits" not in row:
                    phase = -math.radians(row["rx2AppliedDeg"])
                    beam_floor = noise_power(coherent(*prior, *floors, phase))
            for tick, payload, source in labeled:
                sample = round(tick * RATE / CLOCK)
                if row["status"] == "scored" and "phaseFits" in row:
                    phase = phase_radians(row, np.arange(sample-GUARD-GAP, sample+BURST))
                    # Estimate the idle floor using the beam weight at this reply on prior IQ.
                    beam_floor = noise_power(coherent(*prior, *floors, phase[-BURST]))
                snr, angle = measure_event(raw, sample, delay, floors, phase, beam_floor)
                carriers = [matched_fit(fit, payload, tick + shift) if name in source else None
                            for fit, name, shift in zip(fits, ("RX1", "RX2"), (0, delay * (CLOCK // RATE)))]
                observations.append(dict(carriers=carriers, tick=tick, payload=payload, source=source, snrDb=snr,
                                         rx2MinusRx1Deg=angle))
    return sorted(observations, key=lambda event: (event["tick"], event["payload"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rx1", "rx2", "report", "demod", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--carrier", type=Path, help="adsb-carrier binary (default alongside demod)")
    args = parser.parse_args()
    carrier = (args.carrier or args.demod.with_name("adsb-carrier")).resolve()
    report = json.loads(args.report.read_text())
    with tempfile.TemporaryDirectory() as tmp:
        events = measure((args.rx1, args.rx2), report, args.demod.resolve(), Path(tmp), carrier)
    header = dict(inputs=report["inputs"], decoderSha256=report["decoderSha256"],
                  reportSha256=sha(args.report), carrierSha256=sha(carrier), nominalCenterHz=1_090_000_000,
                  clockHz=CLOCK, snrOrder=["RX1", "RX2", "beam"])
    args.output.write_text("".join(json.dumps(r, allow_nan=False, separators=(",", ":")) + "\n"
                                   for r in (header, *events)))

"""Evaluate track-referenced receive phases on a paired 2.4 MS/s sc16q11 capture."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core/scripts"))
from coherent_iq import beast_frames, coherent, noise_power, phase_measurement, union

RATE, CLOCK = 2_400_000, 12_000_000
START, WINDOW, TRIALS = 24, 6, 12
CHANNELS = ("rx1", "rx2")


def sha(path):
    with path.open("rb") as f:
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
        return digest.hexdigest()


def run(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def frames(path, origin=0):
    return [(t + origin, p, s) for t, p, s in beast_frames(path.read_bytes())
            if len(p) == 28 and int(p[:2], 16) >> 3 == 17]


def near(index, event, tol=20):
    t, p, _ = event
    ticks = index.get(p, ())
    i = bisect_left(ticks, t-tol)
    return i < len(ticks) and ticks[i] <= t+tol


def indexed(stream):
    result = defaultdict(list)
    for t, p, _ in stream:
        result[p].append(t)
    for ticks in result.values():
        ticks.sort()
    return result


def write_beast(path, events):
    with path.open("wb") as f:
        for t, p, s in events:
            body = t.to_bytes(6, "big") + bytes([s]) + bytes.fromhex(p)
            f.write(b"\x1a3" + body.replace(b"\x1a", b"\x1a\x1a"))


def complex_samples(raw, begin, end):
    return raw[begin:end].astype(np.float32).view(np.complex64).ravel() / 2048


def trial_beast(demod, work, values, origin):
    # Preserve guard samples on both sides of each scored window.
    path = work / "trial.cf32"
    values.astype("<c8", copy=False).tofile(path)
    out = work / "trial.beast"
    run(demod, path, "--format", "cf32", "--rate", str(RATE), "--weak-bits", "0", "--beast", out)
    return frames(out, origin)


def pulse_check(signal, relative_tick, payload):
    """Timing-cued second reading. Slice all 112 PPM bits without using their values."""
    start = relative_tick / 5
    data = abs(signal[max(0, int(start)-4):int(start)+300])
    if len(data) < 295:
        return False
    center = start - int(start) + 4 + (8 + np.arange(112) + .25) * 2.4
    axis = np.arange(len(data))
    for delta in np.arange(-1.0, 1.01, .2):
        first = np.interp(center + delta, axis, data)
        second = np.interp(center + 1.2 + delta, axis, data)
        if np.packbits(first > second).tobytes().hex().upper() == payload:
            return True
    return False


def tracks_from_union(tools, work, ab, names_before=START):
    path = work / "ab.beast"
    write_beast(path, ab)
    rec, decoded = work / "ab.adsbrec", work / "ab.jsonl"
    run(tools / "adsb-beast-import", path, "-o", rec)
    run(tools / "adsb-decode", rec, "-o", decoded)
    # The importer timestamps the first frame at zero.
    zero = ab[0][0] / CLOCK
    tracks, names = defaultdict(list), {}
    for line in decoded.read_text().splitlines():
        row = json.loads(line)
        t = row["t"] + zero
        if row.get("st") != "ok":
            continue
        if row.get("cs") and t < names_before:
            names[row["icao"]] = row["cs"].strip()
        if row.get("pos") and "alt" in row and not row.get("ground"):
            lat, lon, _ = row["pos"]
            tracks[row["icao"]].append([round(t, 5), lat, lon, row["alt"]])
    return tracks, names


def calibrate(raw, pilots, start, delay, noise):
    phases = []
    for tick, _, _ in pilots:
        if (start-12)*CLOCK <= tick < (start-.001)*CLOCK:
            s = round(tick/5)
            a = complex_samples(raw[0], s, s+288)
            b = complex_samples(raw[1], s+delay, s+delay+288)
            result = phase_measurement(a, b, *noise)
            if result:
                phases.append(result[0])
    z = np.mean(np.exp(1j*np.array(phases))) if phases else 0j
    return len(phases), float(abs(z)), float(np.angle(z))


def trial_starts(samples, full_span=False):
    # Leave IQ for the decoder guard after the last complete scoring window.
    available = (samples - round(.03 * RATE) - START * RATE) // (WINDOW * RATE)
    count = available if full_span else TRIALS
    if count < 1 or count > available:
        raise ValueError("recording is too short for the requested six-second windows")
    return range(START, START + count * WINDOW, WINDOW)


def evaluate(rx1, rx2, tools, work, label, targets=None, full_span=False):
    paths = (rx1, rx2)
    demod = tools / "adsb-demod"
    inputs = [sha(p) for p in paths]
    raw = [np.memmap(p, dtype="<i2", mode="r").reshape(-1, 2) for p in paths]
    if len(raw[0]) != len(raw[1]):
        raise ValueError("need equal-length paired IQ")
    starts = trial_starts(len(raw[0]), full_span)
    single = []
    for ch, path in zip(CHANNELS, paths):
        out = work / (ch + ".beast")
        run(demod, path, "--format", "sc16q11", "--rate", str(RATE), "--weak-bits", "0", "--beast", out)
        single.append(frames(out))
    ab = union(*single)
    full = indexed(ab)
    tracks, names = tracks_from_union(tools, work, ab, math.inf if targets else START)
    second = indexed(single[1])
    shared = defaultdict(list)
    deltas = []
    for event in single[0]:
        t, p, _ = event
        if near(second, event):
            shared[p[2:8]].append(event)
            if t < START*CLOCK:
                deltas.append(min(second[p], key=lambda q: abs(t-q))-t)
    if len(deltas) < 20 or np.percentile(abs(np.array(deltas)-np.median(deltas)), 95) > 5:
        raise ValueError("no stable sample alignment from common calibration frames")
    delay = round(float(np.median(deltas))/5)
    scores = Counter({icao: sum(t < START*CLOCK for t, _, _ in events) for icao, events in shared.items()
                      if any(f[0] < START and f[3] > 1000 for f in tracks[icao])})
    selected = targets or [icao for icao, n in sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))[:3] if n >= 3]
    if targets and any(not re.fullmatch('[0-9A-F]{6}', key) or not tracks.get(key) for key in targets):
        raise ValueError("each requested ICAO address needs a decoded airborne position")
    if not selected:
        raise ValueError("no airborne calibration tracks")
    report = {"capture": label, "rate": RATE, "start": START, "window": WINDOW,
              "timingAnchors":len(deltas), "rx2DelaySamples":delay,
              "inputs": inputs, "decoderSha256": sha(demod),
              "tracks": {key: {"callsign": names.get(key, ""), "calibrationShared": sum(t < START*CLOCK for t, _, _ in shared[key]),
                                "fixes": tracks[key], "trials": []} for key in selected}}
    print("Study tracks:", selected, flush=True)
    for start in starts:
        end = start + WINDOW
        begin = start*RATE - RATE//50
        stop = end*RATE + RATE//50
        a = complex_samples(raw[0], begin, stop)
        b = complex_samples(raw[1], begin+delay, stop+delay)
        # Freeze channel scaling using idle-floor estimates from the preceding second.
        noise = [noise_power(complex_samples(ch, (start-1)*RATE, start*RATE)[::8]) for ch in raw]
        origin = begin*5
        def score(stream, key):
            return union([e for e in stream if e[1][2:8] == key and start*CLOCK <= e[0] < end*CLOCK])
        magnitude = .01*np.hypot(abs(a)/math.sqrt(noise[0]), abs(b)/math.sqrt(noise[1]))/math.sqrt(2)
        mag = trial_beast(demod, work, magnitude, origin)
        for key in selected:
            n, stability, phase = calibrate(raw, shared[key], start, delay, noise)
            base = score(ab, key)
            row = {"start":start, "end":end, "pilots":n, "phaseConcentration":round(stability,3),
                   "rx1":len(score(single[0],key)), "rx2":len(score(single[1],key)),
                   "union":len(base), "magnitude":len(score(mag,key))}
            report["tracks"][key]["trials"].append(row)
            if n < 3 or stability < .6:
                row["status"] = "insufficient phase calibration"
                continue
            beam = (.01*coherent(a,b,*noise,phase)).astype(np.complex64)
            output = score(trial_beast(demod, work, beam, origin), key)
            # Reject duplicate/retimed copies of baseline messages within 200 us.
            additions = [event for event in output if not near(full,event,2400)]
            mag_index = indexed(mag)
            opposite = .01*coherent(a,b,*noise,phase+np.pi)
            control = score(trial_beast(demod, work, opposite, origin), key)
            beam_index = indexed(output)
            row.update(status="scored", rx2AppliedDeg=round(-math.degrees(phase),2),
                       beam=len(output), opposite=len(control),
                       missedByBeam=sum(not near(beam_index,event,2400) for event in base),
                       additions=[{"tick":t,"payload":p,"alsoMagnitude":near(mag_index,(t,p,s),2400),
                                   "pulseCheck":pulse_check(beam,t-origin,p)} for t,p,s in additions])
        print("Finished", start, "to", end, flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rx1", "rx2", "tools", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--capture", required=True, help="capture identifier and start label")
    parser.add_argument("--tracks", nargs="+", type=str.upper, help="specific ICAO addresses to score")
    parser.add_argument("--full-span", action="store_true", help="score all complete windows after calibration")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        result = evaluate(args.rx1, args.rx2, args.tools.resolve(), Path(tmp), args.capture, args.tracks, args.full_span)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")

"""Replay only skipped helicopter intervals with a frozen, other-day antenna fit."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import math
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from analyze_recording import save_report
from fit_pass_array import WAVELENGTH, local_vectors
from track_pass import (CLOCK, RATE, complex_samples, frames, indexed, near,
                        noise_power, run, sha, tracks_from_union, union)
from track_phase import phase_radians

REFERENCE = Path(__file__).resolve().parents[1] / "matlab/beamforming/dec14-helicopters.json"
RATIOS = {"1:1": 1., "4:1": .25, "1:4": 4., "16:1": .0625, "1:16": 16.}
MATCH = 2400  # 200 us, including retimed copies from other paths


def predict(times, vectors, second, model):
    """Forecast a one-second phase ramp from prior receiver-only fixes."""
    keep = (times >= second - 6) & (times < second - .001)
    t = times[keep]
    if not len(t) or second - t[-1] > 5:
        return None
    xyz = vectors[keep]
    velocity = np.zeros(3)
    if t[-1] - t[0] >= 1:
        dt = t - t.mean()
        velocity = (dt @ xyz) / (dt @ dt)
    positions = xyz[-1] + (second - t[-1] + np.arange(2))[:, None] * velocity
    u = positions / np.linalg.norm(positions, axis=1)[:, None]
    phase = np.radians(model["offsetDeg"]) + (2*np.pi / WAVELENGTH) * (u @ model["enuM"])
    return dict(second=second, lastFix=float(t[-1]), phaseRad=float(phase[0]),
                rateRadPerSec=float(phase[1] - phase[0]))


def intervals(track, site, model):
    fixes = np.asarray(track["fixes"])
    vectors = local_vectors(site["rx1"], fixes[:, 1:], site["baroToEllipsoidOffsetM"])
    for row in track["trials"]:
        if row["status"] != "insufficient phase calibration":
            continue
        spans = []
        for second in range(row["start"], row["end"]):
            fit = predict(fixes[:, 0], vectors, second, model)
            if fit is None:
                continue
            if not spans or second != spans[-1]["end"]:
                spans.append(dict(start=second, end=second, phaseFits=[]))
            spans[-1]["phaseFits"].append(fit)
            spans[-1]["end"] += 1
        yield dict(start=row["start"], end=row["end"], union=row["union"], spans=spans)


def decode(demod, data, first, span, key):
    # Send the same CF32 samples as trial_beast without writing full windows to disk.
    iq = np.ascontiguousarray(data, dtype="<c8")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "trial.beast"
        subprocess.run([demod, "-", "--format", "cf32", "--rate", str(RATE),
                        "--weak-bits", "0", "--beast", out], input=memoryview(iq).cast("B"),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        return union(e for e in frames(out, first * 5) if e[1][2:8] == key
                     and span["start"] * CLOCK <= e[0] < span["end"] * CLOCK)


def floors_at(raw, start):
    return [noise_power(complex_samples(ch, (start-1)*RATE, start*RATE)[::8]) for ch in raw]


def rotate(a, b, first, floors, span):
    # Cache the RX2 rotation for all five amplitude ratios and their pi flips.
    rotated = np.empty(len(b), dtype=np.complex128)
    for i in range(0, len(b), RATE // 4):
        j = min(len(b), i + RATE // 4)
        phase = phase_radians(span, np.arange(first+i, first+j))
        rotated[i:j] = np.exp(-1j*phase) / math.sqrt(floors[1]) * b[i:j]
    return a / math.sqrt(floors[0]), rotated


def combine(a, rotated, ratio):
    return (.01 * ((a + ratio*rotated) / math.hypot(1, ratio))).astype("<c8")


def scan(raw, demod, key, start, span):
    first, last = span["start"]*RATE - RATE//50, span["end"]*RATE + RATE//50
    floors = floors_at(raw, start)
    a, b = [complex_samples(ch, first, last) for ch in raw]
    def detect(x):
        return [(t, p) for t, p, _ in decode(demod, x, first, span, key)]
    found = {}
    for name, channel, floor in zip(("rx1", "rx2"), (a, b), floors):
        found[name] = detect(.01 * channel / np.sqrt(floor))
    found["magnitude"] = detect(.01 * np.hypot(abs(a)/math.sqrt(floors[0]),
                                               abs(b)/math.sqrt(floors[1])) / math.sqrt(2))
    a, rotated = rotate(a, b, first, floors, span)
    for name, ratio in RATIOS.items():
        found[name] = detect(combine(a, rotated, ratio))
        found["flip" + name] = detect(combine(a, rotated, -ratio))
    span["found"] = found
    print(key, span["start"], span["end"], "equal/flip", len(found["1:1"]),
          len(found["flip1:1"]), flush=True)


def replay(raw, demod, ref, site, model, singles, jobs):
    baseline = union(*singles)
    windows = []
    for key, track in ref["tracks"].items():
        targets = [e for e in baseline if e[1][2:8] == key]
        for window in intervals(track, site, model):
            base = [e for e in targets if window["start"]*CLOCK <= e[0] < window["end"]*CLOCK]
            if len(base) != window["union"]:
                raise ValueError(f"baseline differs at {key} {window['start']}")
            for span in window["spans"]:
                span["union"] = sum(span["start"]*CLOCK <= e[0] < span["end"]*CLOCK for e in base)
            windows.append(dict(icao=key, **window))
    args = [(w["icao"], w["start"], span) for w in windows for span in w["spans"]]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(lambda arg: scan(raw, demod, *arg), args))
    return windows


def events(windows, lanes):
    return union(*([(t, p, 0) for window in windows for span in window["spans"]
                    for t, p in span["found"][lane]] for lane in lanes), tolerance=MATCH)


def candidates(windows, baseline, ref):
    # Reject identical messages near any single-channel hit, even outside this span.
    previous = [(e["tick"], e["payload"], 0)
                for tr in ref["tracks"].values() for w in tr["trials"]
                for e in w.get("additions", []) + w.get("weighted", {}).get("added", [])]
    existing = indexed(baseline + previous)
    matched = indexed(events(windows, ["rx1", "rx2"]))
    magnitude = indexed(events(windows, ["magnitude"]))
    rows = []
    for w in windows:
        for span in w["spans"]:
            for lane, hits in span["found"].items():
                if lane in ("rx1", "rx2", "magnitude"):
                    continue
                for tick, payload in hits:
                    event = (tick, payload, 0)
                    if not near(existing, event, MATCH):
                        rows.append(dict(tick=tick, payload=payload, lane=lane, window=w["start"],
                                         start=span["start"], windowedSingle=near(matched, event, MATCH),
                                         alsoMagnitude=near(magnitude, event, MATCH)))
    return rows


def snippets(raw, windows, rows, folder):
    lookup = {(w["icao"], span["start"]): span for w in windows for span in w["spans"]}
    names = ("beam", "rx1", "rx2")
    with ExitStack() as stack:
        files = [stack.enter_context((folder / (n+".sigmf-data")).open("wb")) for n in names]
        floors = {}
        for row in rows:
            base = row["tick"] // 5 - 1024
            if row["window"] not in floors:
                floors[row["window"]] = floors_at(raw, row["window"])
            span = lookup[row["payload"][2:8], row["start"]]
            a, b = [complex_samples(ch, base, base+4096) for ch in raw]
            ratio = RATIOS[row["lane"].removeprefix("flip")]
            if row["lane"].startswith("flip"):
                ratio *= -1
            beam = combine(*rotate(a, b, base, floors[row["window"]], span), ratio)
            for data, f in zip((beam, a, b), files):
                data.astype("<c8", copy=False).tofile(f)
    return names


def crosscheck(raw, windows, rows, matlab, folder):
    from check_track_pass import matlab_string
    if not rows:
        return
    receiver = Path(__file__).resolve().parents[1] / "matlab"
    jobs = [f"addpath({matlab_string(receiver)})"]
    meta = {"global": {"core:datatype": "cf32_le", "core:sample_rate": RATE, "core:num_channels": 1},
            "captures": [{"core:sample_start": 0}], "annotations": []}
    names = snippets(raw, windows, rows, folder)
    for name in names:
        src, dst = folder / (name+".sigmf-meta"), folder / (name+".beast")
        src.write_text(json.dumps(meta))
        jobs.append(f"decodeSigmf({matlab_string(src)},{matlab_string(dst)},"
                    "preambleStudyReceiver('soft',true,0.75,'sequence',true,false))")
    subprocess.run([matlab, "-batch", ";".join(jobs)], check=True)
    for name in names:
        lookup = indexed(frames(folder / (name+".beast")))
        for i, row in enumerate(rows):
            tick = (i*4096 + 1024)*5 + row["tick"] % 5
            row.setdefault("matlab", {})[name] = near(lookup, (tick, row["payload"], 0), 20)


def rtl_check(path, baseline, targets, rows):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core/bench"))
    from recovery_comparison import align_rtl, RTL_TOLERANCE
    # Neither helicopter participates in fitting or checking the clock.
    local = [(t, p) for t, p, _ in baseline if p[2:8] not in targets]
    aligned, stats = align_rtl(local, [(t, p) for t, p, _ in frames(path)])
    external = indexed((t, p, 0) for t, p in aligned)
    for row in rows:
        row["rtl"] = near(external, (row["tick"], row["payload"], 0), RTL_TOLERANCE)
    return dict(sha256=sha(path), **stats)


def group_candidates(rows):
    """Count an exact payload once across the five weights and both signs."""
    groups = []
    for r in sorted(rows, key=lambda row: row["tick"]):
        g = next((item for item in reversed(groups) if item["payload"] == r["payload"]
                  and r["tick"] - item["tick"] <= MATCH), None)
        if g is None:
            g = dict(tick=r["tick"], payload=r["payload"], lanes=[], confirmedLanes=[],
                     single=False, magnitude=False, rtl=False)
            groups.append(g)
        g["lanes"].append(r["lane"])
        # Different combinations may retime the same packet. A single-channel
        # match at any of those times vetoes it for both phase signs.
        g["single"] |= r["windowedSingle"] or r["matlab"]["rx1"] or r["matlab"]["rx2"]
        g["magnitude"] |= r["alsoMagnitude"]
        g["rtl"] |= r["rtl"]
        if r["matlab"]["beam"]:
            g["confirmedLanes"].append(r["lane"])
    return groups


def summarize(windows, groups):
    counts = dict(skipped=len(windows), baseline=sum(w["union"] for w in windows),
                  coveredBaseline=sum(s["union"] for w in windows for s in w["spans"]))
    lengths = [sum(s["end"]-s["start"] for s in w["spans"]) for w in windows]
    counts.update(full=sum(n == 6 for n in lengths), partial=sum(0 < n < 6 for n in lengths),
                  seconds=sum(lengths))
    for label, prefix in [("geometry", ""), ("opposite", "flip")]:
        lanes = [prefix + name for name in RATIOS]
        names = set(lanes)
        new = [g for g in groups if names.intersection(g["lanes"])]
        reproduced = [g for g in new if names.intersection(g["confirmedLanes"])]
        confirmed = [g for g in reproduced if not g["single"]]
        counts[label] = dict(candidates=len(new), matlabBeam=len(reproduced),
                             alsoSingle=len(reproduced)-len(confirmed), confirmed=len(confirmed),
                             confirmedWindows=len({g["tick"] // (6*CLOCK) for g in confirmed}),
                             equal=sum(prefix+"1:1" in g["confirmedLanes"] for g in confirmed),
                             rtl=sum(g["rtl"] for g in confirmed), magnitude=sum(g["magnitude"] for g in confirmed),
                             allDecodes=len(events(windows, lanes)), equalDecodes=len(events(windows, [prefix+"1:1"])))
    counts["bothSigns"] = sum(not g["single"] and bool(set(g["confirmedLanes"]).intersection(RATIOS))
                              and any(n.startswith("flip") for n in g["confirmedLanes"]) for g in groups)
    return counts


def finish(windows, rows, baseline, rtl, ref):
    clock = rtl_check(rtl, baseline, ref["tracks"], rows)
    groups = group_candidates(rows)
    summary = {key: summarize([w for w in windows if w["icao"] == key],
                              [g for g in groups if g["payload"][2:8] == key])
               for key in ref["tracks"]}
    return dict(summary=summary, rtlClock=clock, groups=groups, candidates=rows, windows=windows)


def main(args):
    ref = json.loads(REFERENCE.read_text())
    site, fit = [json.loads(p.read_text()) for p in (args.site, args.fit)]
    paths = (args.rx1, args.rx2)
    demod = args.tools / "adsb-demod"
    if (ref["rate"] != RATE or ref["rx2DelaySamples"] != 0 or sha(demod) != ref["decoderSha256"]
            or [sha(p) for p in paths] != ref["inputs"] or site["inputs"] != ref["inputs"]
            or sha(args.site) != fit["siteSha256"]):
        raise ValueError("expected the original aligned December 14 pair, site and decoder")
    training = fit["comparisonToReference"]
    model = training["models"][training["bestTrainingOrder"]]
    raw = [np.memmap(p, dtype="<i2", mode="r").reshape(-1, 2) for p in paths]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        singles = []
        for i, path in enumerate(paths):
            out = folder / f"single{i}.beast"
            run(demod, path, "--format", "sc16q11", "--rate", str(RATE), "--weak-bits", "0", "--beast", out)
            singles.append(frames(out))
        baseline = union(*singles)
        tracks, _ = tracks_from_union(args.tools, folder, baseline)
        if any(tracks[key] != track["fixes"] for key, track in ref["tracks"].items()):
            raise ValueError("receiver-only fixes differ from the helicopter pass")
        windows = replay(raw, demod, ref, site, model, singles, args.jobs)
        rows = candidates(windows, baseline, ref)
        crosscheck(raw, windows, rows, args.matlab, folder)
        result = finish(windows, rows, baseline, args.rtl, ref)
    result.update(inputs=ref["inputs"], decoderSha256=ref["decoderSha256"], referenceSha256=sha(REFERENCE),
                  fitSha256=sha(args.fit), enuM=model["enuM"], offsetDeg=model["offsetDeg"])
    save_report(args.output, result, [*paths, REFERENCE, args.site, args.fit, args.rtl, demod])
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rx1", "rx2", "site", "fit", "tools", "matlab", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--rtl", type=Path, required=True, help="December 14 clean RTL-SDR Beast stream")
    parser.add_argument("--jobs", type=int, default=1, help="concurrent spans, each up to about 1 GB")
    main(parser.parse_args())

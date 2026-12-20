"""Compare the same five DF17 recovery paths on simulated or synchronized IQ."""

import argparse
from collections import defaultdict, deque
import hashlib
import importlib.util
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


MODES = load_script("paired-kalman-replay").MODES
paired = load_script("score-paired-kalman")
score = load_script("iq-score")
RATE = 2_400_000
TICKS_PER_SAMPLE = paired.TICKS_PER_SECOND // RATE
RTL_TOLERANCE = 120  # 10 microseconds, as in the December 14 pass study.
# Both extensions start from the default position prior independently.
PARENT = {"ordinary": "clean", "legacy": "ordinary", "fallback": "legacy", "sic": "legacy"}


def decode(tools, work, source):
    outputs = {}
    for mode in ("clean", *PARENT):
        path = work / f"{mode}.beast"
        if mode == "sic":
            command = [tools / "adsb-sic", *source, "--primary", work / "primary.beast"]
        else:
            command = [tools / "adsb-demod", *source, *MODES[mode]]
        subprocess.run([*command, "--beast", path], check=True, stdout=sys.stderr)
        outputs[mode] = sorted(paired.df17(path))
    if (work / "primary.beast").read_bytes() != (work / "legacy.beast").read_bytes():
        raise ValueError("SIC first pass differs from the default decoder")
    return outputs


def split_matches(events, reference, tolerance=paired.TOLERANCE):
    """Partition sorted events by exact bytes and time, consuming each reference once."""
    available = defaultdict(deque)
    for tick, payload in reference:
        available[payload].append(tick)
    matched, unmatched = [], []
    for tick, payload in events:
        ticks = available[payload]
        while ticks and ticks[0] < tick - tolerance:
            ticks.popleft()
        if ticks and ticks[0] <= tick + tolerance:
            ticks.popleft()
            matched.append((tick, payload))
        else:
            unmatched.append((tick, payload))
    return matched, unmatched


def align_rtl(clean, rtl):
    """Map the RTL clock to local ticks using alternating unique, uncorrected DF17s."""
    local = paired.index(clean)
    external = paired.index(rtl)
    anchors = sorted((ticks[0], external[p][0]) for p, ticks in local.items()
                     if len(ticks) == 1 and len(external.get(p, ())) == 1)
    if len(anchors) < 24:
        raise ValueError("too few unique clean payloads to validate RTL clock drift")
    training, holdout = anchors[::2], anchors[1::2]
    # Use long baselines to estimate rate. Medians tolerate a minority of
    # repeated transmissions that happen to occur only once in each decode.
    half = len(training) // 2
    slopes = [(t2 - t1) / (r2 - r1)
              for (t1, r1), (t2, r2) in zip(training, training[half:]) if r2 > r1]
    if len(slopes) < half / 2:
        raise ValueError("inconsistent RTL anchor order")
    scale = median(slopes)
    offset = median(t - r * scale for t, r in training)
    hits = sum(abs(t - (r * scale + offset)) <= RTL_TOLERANCE for t, r in holdout)
    if hits < 0.9 * len(holdout):
        raise ValueError(f"only {hits}/{len(holdout)} RTL validation anchors within 10 us")
    report = dict(training=len(training), validation=len(holdout), validation_hits=hits,
                  offset_ticks=offset, scale=scale)
    return [(tick * scale + offset, p) for tick, p in rtl], report


def field_delta(events, baseline, companion, rtl=None):
    retained, added = split_matches(events, baseline)
    # A companion copy of a retained reply cannot also validate a duplicate.
    _, unused = split_matches(companion, retained)
    exact, unresolved = split_matches(added, unused)
    result = dict(added=len(added), lost=len(baseline) - len(retained), companion=len(exact))
    if rtl is not None:
        _, unused = split_matches(rtl, retained, RTL_TOLERANCE)
        # Prioritize overlapping evidence before crediting an RTL-only addition.
        both, unused = split_matches(unused, exact, RTL_TOLERANCE)
        independent, unresolved = split_matches(unresolved, unused, RTL_TOLERANCE)
        result.update(rtl_only=len(independent), both=len(both))
    result["unresolved"] = len(unresolved)
    return result


def field_scores(outputs, remote, rtl=None):
    offset, anchors, p99 = paired.fit_offset(paired.index(outputs["clean"]), paired.index(remote))
    companion = [(tick + offset, payload) for tick, payload in remote]
    report = dict(offset_ticks=offset, clean_anchors=anchors, p99_ticks=p99)
    if rtl is not None:
        rtl, report["rtl_clock"] = align_rtl(outputs["clean"], rtl)
    rows = {}
    for mode, events in outputs.items():
        row = dict(df17=len(events), aircraft=len({payload[2:8] for _, payload in events}))
        for baseline in {"clean", PARENT.get(mode, "clean")}:
            row[f"vs_{baseline}"] = field_delta(events, outputs[baseline], companion, rtl)
        rows[mode] = row
    report["results"] = rows
    return report


def synthetic_scores(outputs, annotations):
    truth = [a for a in annotations if int(a["adsb:hex"][:2], 16) >> 3 == 17]
    groups = defaultdict(list)
    for a in truth:
        key = "overlap" if a["adsb:collided"] else "isolated"
        key += "_below_15dB" if a["adsb:snr_db"] < 15 else "_at_least_15dB"
        groups[key].append(a)
    hits = {}
    rows = {}
    for mode, events in outputs.items():
        pairs = []
        unmatched, _ = score.score_by_time(truth, events, TICKS_PER_SAMPLE, offset=0, matched_pairs=pairs)
        hits[mode] = {i for i, a in enumerate(truth) if a["_hit"]}
        row = dict(matched=len(hits[mode]), unmatched=len(unmatched),
                   aircraft=len({a["adsb:hex"][2:8] for _, a in pairs}))
        for baseline in {"clean", PARENT.get(mode, "clean")}:
            row[f"vs_{baseline}"] = dict(added=len(hits[mode] - hits[baseline]),
                                         lost=len(hits[baseline] - hits[mode]))
        for tick, a in pairs:
            a["_error_ns"] = (tick / TICKS_PER_SAMPLE - a["adsb:sample_pos"]) * 1e9 / RATE
        row["strata"] = {}
        for key, group in groups.items():
            errors = [a["_error_ns"] for a in group if a["_hit"]]
            row["strata"][key] = dict(total=len(group), matched=len(errors),
                                      abs_p99_ns=score.timing_distribution(errors)["abs_p99_ns"])
        row["timing"] = score.timing_distribution([a["_error_ns"] for _, a in pairs])
        rows[mode] = row
    return dict(df17_truth=len(truth), results=rows)


def excerpt(path, dest, start, seconds):
    digest = hashlib.sha256()
    with path.open("rb") as raw, dest.open("wb") as out:
        raw.seek(start * RATE * 4)
        remaining = seconds * RATE * 4
        while remaining:
            block = raw.read(min(remaining, 1024 * 1024))
            if not block:
                raise ValueError(f"{path.name} ends before the requested window")
            out.write(block)
            digest.update(block)
            remaining -= len(block)
    return digest.hexdigest()


def run(args, work):
    if args.synthetic:
        scenario = work / "scenario"
        subprocess.run([args.tools / "adsb-iqsynth", "-o", scenario, "--format", "cs16",
                        "--aircraft", "150", "--duration", "12", "--noise-figure", "13",
                        "--tx-offset-sd", "13.5e3", "--tx-offset-tail", "0.29,33e3,224e3",
                        "--pulse-jitter", "0.06,0.06,0.07,0.25",
                        "--seed", "20261219", "--threads", "2"], check=True, stdout=sys.stderr)
        meta = scenario.with_suffix(".sigmf-meta")
        outputs = decode(args.tools, work, [meta])
        return synthetic_scores(outputs, json.loads(meta.read_text())["annotations"])

    streams = []
    report = dict(start_s=args.start, duration_s=args.seconds, sha256=[])
    source = work / "clip.sc16"
    for path in args.pair:
        report["sha256"].append(excerpt(path, source, args.start, args.seconds))
        streams.append(decode(args.tools, work, [source, "--format", "sc16q11", "--rate", str(RATE)]))
    if report["sha256"][0] == report["sha256"][1]:
        raise ValueError("identical data cannot corroborate the other channel")
    rtl = None
    if args.rtl:
        path = work / "rtl.beast"
        subprocess.run([args.tools / "adsb-demod", args.rtl, "--format", "cu8", "--rate", str(RATE),
                        *MODES["clean"], "--beast", path], check=True, stdout=sys.stderr)
        rtl = sorted(paired.df17(path))
    report["rx1"] = field_scores(streams[0], streams[1]["clean"], rtl)
    report["rx2"] = field_scores(streams[1], streams[0]["clean"], rtl)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tools", type=Path)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--synthetic", action="store_true", help="generate a fixed 12 s scenario")
    inputs.add_argument("--pair", nargs=2, type=Path, metavar=("RX1", "RX2"),
                        help="synchronized 2.4 MS/s SC16Q11 recordings")
    parser.add_argument("--start", type=int, help="first second of the paired window")
    parser.add_argument("--seconds", type=int, help="duration of the paired window")
    parser.add_argument("--rtl", type=Path, help="independent continuous 2.4 MS/s cu8 capture")
    args = parser.parse_args()
    if args.synthetic and (args.start is not None or args.seconds is not None or args.rtl):
        parser.error("--start, --seconds and --rtl only apply to --pair")
    if args.pair and (args.start is None or args.start < 0 or args.seconds is None or args.seconds <= 0):
        parser.error("--pair requires nonnegative --start and positive --seconds")
    if args.pair:
        for path in args.pair:
            if path.stat().st_size < (args.start + args.seconds) * RATE * 4:
                parser.error(f"{path.name} ends before the requested window")
        if args.pair[0].samefile(args.pair[1]):
            parser.error("--pair requires two distinct recordings")
        if args.rtl and any(args.rtl.samefile(path) for path in args.pair):
            parser.error("--rtl requires a separate receiver recording")
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(run(args, Path(directory)), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

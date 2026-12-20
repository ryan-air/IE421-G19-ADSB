"""Pool matching beam, recovery and phase reports across disjoint IQ windows.

Example: python3 bench/coherent/summarize_batch.py data/box-rx-pull/analysis --csv windows.csv

RF gain is weighted by replies with all three SNRs. Phase medians and wins
describe windows, which can share aircraft and a common training capture.
Each recovery row compares with its own baseline on the same receiver.
"""

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import re
from statistics import median


CHANNELS = ("rx1", "rx2")
REPORTS = ("beam", "recovery", "phase")
BASELINE = {"ordinary": "clean", "legacy": "ordinary", "fallback": "legacy", "sic": "legacy"}
DELTAS = ("added", "lost", "companion", "unresolved")
STAMP = r"\d{8}T\d{6}(?:\.\d{1,9})?"


def capture_time(value):
    seconds, _, fraction = value.partition(".")
    return seconds, fraction.ljust(9, "0")


def check_inputs(stamp, beam, recovery, phase):
    inputs = beam["inputs"]
    if (beam["schema"] != "adsb-recording-rf-v1" or len(inputs) != 2 or len(set(inputs)) != 2
            or any(not re.fullmatch("[0-9a-f]{64}", value) for value in inputs)
            or inputs != recovery["sha256"] or inputs != phase["validationInputs"]):
        raise ValueError("expected the same ordered RX1 and RX2 SHA-256 hashes in all reports")
    if set(phase["trainingInputs"]).intersection(inputs):
        raise ValueError("phase validation reuses training IQ")
    if (beam["samples"] != [recovery["sample_count"]] * 2 or beam["rate"] != recovery["sample_rate_hz"]
            or beam["formats"] != [recovery["format"]] * 2 or recovery["start_s"] != 0):
        raise ValueError("different sample ranges, rates or formats")
    if "files" in recovery:
        rx1, rx2 = recovery["files"]
        stem = rx1.removesuffix("_rx1.dat")
        if (not re.fullmatch(rf"{STAMP}_{re.escape(stamp)}_{STAMP}", stem)
                or [rx1, rx2] != [f"{stem}_{ch}.dat" for ch in CHANNELS]):
            raise ValueError("capture names disagree with the timestamp or receiver order")
    # Beam and recovery can use different builds. Require each to stay
    # consistent across windows, including the phase training set and site.
    return dict(beam_decoder=beam["decoderSha256"], recovery_tools=recovery.get("tool_sha256"),
                recovery_script=recovery.get("recovery_script_sha256"),
                phase_training=phase["trainingInputs"], training_report=phase.get("trainingReportSha256"),
                site=phase.get("siteSha256"),
                spacing_m=phase.get("nominalSpacingM"))


def rf_counts(beam):
    counts = Counter()
    gains = []
    for track in beam["tracks"].values():
        for event in track["events"]:
            channels = tuple(event["decodedChannels"])
            if channels not in ((1,), (2,), (1, 2)):
                raise ValueError("invalid decoding channels")
            counts[channels] += 1
            a, b = event["channelSnrDb"]
            steered = event["beamSnrDb"]
            if None not in (a, b, steered):
                if not all(math.isfinite(x) for x in (a, b, steered)):
                    raise ValueError("invalid SNR")
                gains.append(round(steered - max(a, b), 2))
    shared = counts[1, 2]
    return dict(rx1=counts[(1,)] + shared, rx2=counts[(2,)] + shared,
                both=shared, union=sum(counts.values())), gains


def gain_summary(gains):
    positive = sum(g > 0 for g in gains)
    return dict(valid_triples=len(gains), positive=positive,
                positive_pct=100 * positive / len(gains) if gains else None,
                median_gain_db=median(gains) if gains else None)


def recovery_counts(results):
    rows = {"clean": {"df17": results["clean"]["df17"]}}
    for mode, reference in BASELINE.items():
        output = results[mode]
        delta = output[f"vs_{reference}"]
        counts = {k: delta[k] for k in DELTAS}
        if "rtl_only" in delta:
            counts.update(rtl_only=delta["rtl_only"], both=delta["both"])
        if (any(n < 0 for n in counts.values())
                or delta["companion"] + delta.get("rtl_only", 0) + delta["unresolved"] != delta["added"]
                or results[reference]["df17"] + delta["added"] - delta["lost"] != output["df17"]):
            raise ValueError(f"inconsistent {mode} recovery counts")
        rows[mode] = dict(df17=output["df17"], **counts)
    return rows


def phase_errors(phase):
    if "unscored" in phase:
        return dict(phase_skip=phase["unscored"], test_aircraft=0, test_bursts=0,
                    constant_deg=None, level_deg=None, free_deg=None)
    level, free = (phase["models"][key] for key in ("levelNominal", "freeTilt"))
    control = level["constantMedianOfAircraftDeg"]
    if control != free["constantMedianOfAircraftDeg"]:
        raise ValueError("inconsistent phase controls")
    return dict(phase_skip="", test_aircraft=phase["testAircraft"], test_bursts=phase["testBursts"],
                constant_deg=control, level_deg=level["medianOfAircraftDeg"], free_deg=free["medianOfAircraftDeg"])


def summarize(root, expected=None):
    sources = {kind: {path.stem for path in (root / kind).glob("*.json")} for kind in REPORTS}
    available = set.union(*sources.values())
    complete = set.intersection(*sources.values())
    missing = {name: [k for k, keys in sources.items() if name not in keys]
               for name in sorted(available - complete)}
    if not complete or (expected is not None and (len(complete) != expected or missing)):
        raise ValueError(f"found {len(complete)} complete windows, {len(missing)} incomplete")
    seen, aircraft, positioned, gains, windows = set(), set(), set(), [], []
    totals = Counter()
    matrix = {ch: {mode: Counter() for mode in ("clean", *BASELINE)} for ch in CHANNELS}
    provenance = None
    previous_end = ("", "")
    for stamp in sorted(complete):
        try:
            beam, recovery, phase = (json.loads((root / kind / f"{stamp}.json").read_text()) for kind in REPORTS)
            config = check_inputs(stamp, beam, recovery, phase)
            if "files" in recovery:
                end = capture_time(recovery["files"][0].split("_")[2])
                if not previous_end <= capture_time(stamp) < end:
                    raise ValueError("overlapping or reversed capture intervals")
                previous_end = end
            if provenance and config != provenance:
                raise ValueError("analysis configuration changed across windows")
            provenance = config
            if seen.intersection(beam["inputs"]):
                raise ValueError("repeated IQ input across windows")
            seen.update(beam["inputs"])
            counts, matched = rf_counts(beam)
            totals.update(counts)
            gains.extend(matched)
            aircraft.update(beam["tracks"])
            fixes = {key for key, track in beam["tracks"].items() if track.get("fixes")}
            positioned.update(fixes)
            timing = beam.get("timing") or {}
            row = dict(timestamp=stamp, seconds=beam["samples"][0] / beam["rate"],
                       aircraft=len(beam["tracks"]), positioned=len(fixes), **counts,
                       delay_samples=timing.get("rx2DelaySamples"),
                       timing_anchors=timing.get("anchors"),
                       **gain_summary(matched), **phase_errors(phase))
            for ch in CHANNELS:
                row[f"{ch}_p99_ticks"] = recovery[ch].get("p99_ticks")
                for mode, stats in recovery_counts(recovery[ch]["results"]).items():
                    matrix[ch][mode].update(stats)
                    row.update({f"{ch}_{mode}_{k}": v for k, v in stats.items()})
                # RF collapses duplicate payloads within 20 ticks and trims to
                # common time, while recovery counts all clean decoder events.
                row[f"{ch}_clean_minus_rf"] = row[f"{ch}_clean_df17"] - counts[ch]
            windows.append(row)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{stamp}: {error}") from error

    scored = [w for w in windows if w["constant_deg"] is not None]
    phase = dict(scored_windows=len(scored), unscored_windows=len(windows) - len(scored))
    for model in ("constant", "level", "free"):
        values = [w[f"{model}_deg"] for w in scored]
        phase[f"{model}_median_deg"] = median(values) if values else None
        if model != "constant":
            phase[f"{model}_wins"] = sum(v < w["constant_deg"] for v, w in zip(values, scored))
    checks = dict(clean_count_mismatches=[w["timestamp"] for w in windows
                  if any(w[f"{ch}_clean_minus_rf"] for ch in CHANNELS)],
                  zero_delay_windows=sum(w["delay_samples"] == 0 for w in windows))
    return dict(windows=len(windows), seconds=math.fsum(w["seconds"] for w in windows),
                incomplete=missing, provenance=provenance,
                checks=checks, rf=dict(aircraft=len(aircraft), positioned=len(positioned),
                                      **totals, **gain_summary(gains)),
                baselines=BASELINE, recovery=matrix, phase=phase), windows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis", type=Path, help="directory containing beam, recovery and phase")
    parser.add_argument("--expected", type=int, help="require exactly this many complete windows")
    parser.add_argument("--csv", type=Path, help="write one row per complete window")
    args = parser.parse_args()
    try:
        result, rows = summarize(args.analysis, args.expected)
        text = json.dumps(result, allow_nan=False, indent=2)
        if args.csv:
            with args.csv.open("w", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=list(dict.fromkeys(k for row in rows for k in row)),
                                        lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
        print(text)
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

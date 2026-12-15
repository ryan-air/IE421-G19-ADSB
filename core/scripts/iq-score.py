#!/usr/bin/env python3
"""Score a decoder's output against adsb-iqsynth's SigMF truth.

    iq-score.py SCENARIO.sigmf-meta DECODED [--json] [--require RULE ...]

DECODED is either
  * a Beast binary stream (readsb --net-connector ...,beast_out): messages
    carry 12 MHz timestamps counted from the first sample, so each one is
    matched to the truth annotation with the same hex at the same time
    (the decoder's constant timestamp offset is estimated from messages
    whose hex occurs once, then +-4 samples are allowed). The timing error
    is reported too.
  * raw text, one message per line as readsb/dump1090 print with --raw
    ("*8D4840D6202CC371C32CE0576098;"). Without times, matching is by hex
    only. DF11 replies (and other unchanged messages) repeat the same hex,
    so a missed early copy is charged to the last one: band rates are only
    exact for Beast input.
Decoded messages with no matching truth are "false" decodes.

Use --clock-metrics for Mode S Beast timestamps referenced to sample zero
at the nominal sample rate (e.g. adsb-demod or the MATLAB SigMF adapter).
This fixes matching at that origin instead of fitting an offset and reports
nominal and calibrated timestamp errors in physical nanoseconds, plus
ordering and inter-arrival diagnostics. It does not measure processing time.

Mode A/C replies (adsb-iqsynth --modeac-rate; truth labels MODEA / MODEC,
adsb:hex = the 2-byte code word) are scored separately from Mode S, so the
Mode S numbers do not change when a scenario or a decoder adds them. Beast
type '1' frames (and 4-digit raw lines) are Mode A/C. With Beast input each
decoded reply is matched to a truth reply at the same time (its own
timestamp offset, estimated from the data: readsb stamps F2, 20.3 us after
F1) with the same code; one at the time of an unmatched truth reply but with
another code is a wrong code, any other a false detection.

Prints the decode rate by SNR band, for clean and collided messages, and by
downlink format. --require checks thresholds and exits 1 if one fails:
    clean>=20:0.95   clean messages with SNR >= 20 dB decoded at >= 95%
    clean>=15<30:0.97  the same within an SNR band (15 <= SNR < 30 dB)
    false<=0         at most 0 false decodes
    false17<=0       at most 0 false DF17 decodes (DF17 has a plain CRC, so a
                     false one means wrong bits; DF11/16/20/21 parity can be
                     satisfied by noise, see readsb)
    all>=0:0.5       every message with SNR >= 0 dB decoded at >= 50%
    timing<=1.0      Beast input: every matched timestamp within 1 sample
    acclean>=15<30:0.95  clean Mode A/C replies (15 <= SNR < 30 dB) decoded
                     with the right code at >= 95%
    acwrong<=0.01    wrong codes at most 1% of the Mode A/C replies found
    acfalse<=N       at most N false Mode A/C detections
    acfalsepm<=X     at most X false Mode A/C detections per minute of recording
"""

import argparse
import collections
import importlib.util
import json
import math
from pathlib import Path
import re
import sys

# The IQ shell checks also load this CLI by file path, with no scripts
# directory on sys.path. Resolve its sibling relative to this file.
_beast_spec = importlib.util.spec_from_file_location("beast_frames", Path(__file__).with_name("beast_frames.py"))
_beast = importlib.util.module_from_spec(_beast_spec)
_beast_spec.loader.exec_module(_beast)
parse_beast = _beast.parse_beast

BANDS = [(-99, 0), (0, 5), (5, 10), (10, 15), (15, 20), (20, 30), (30, 99)]


def load(meta_path, decoded_path, empty_is_beast=False):
    with open(meta_path) as f:
        meta = json.load(f)
    truth = meta["annotations"]
    with open(decoded_path, "rb") as f:
        data = f.read()
    if b"\x1a" in data[:4096] or (empty_is_beast and not data and Path(decoded_path).suffix == ".beast"):
        return meta, truth, parse_beast(data), True
    pat = re.compile(r"^\*([0-9A-Fa-f]{4}|[0-9A-Fa-f]{14}|[0-9A-Fa-f]{28});")
    decoded = []
    for line in data.decode(errors="replace").splitlines():
        m = pat.match(line.strip())
        if m:
            decoded.append((None, m.group(1).upper()))
    return meta, truth, decoded, False


def score_by_hex(truth, decoded):
    remaining = collections.Counter(h for _, h in decoded)
    for a in truth:
        h = a["adsb:hex"]
        a["_hit"] = remaining[h] > 0
        if a["_hit"]:
            remaining[h] -= 1
    return list(remaining.elements()), None


def score_by_time(truth, decoded, ticks_per_sample, tolerance=4.0, *, offset=None, matched_pairs=None):
    by_hex = collections.defaultdict(list)
    for a in truth:
        a["_hit"] = False
        by_hex[a["adsb:hex"]].append(a)
    # Constant offset of the decoder's timestamps (its reference point in the
    # message), from hexes that occur exactly once in the truth.
    if offset is None:
        diffs = sorted(ts / ticks_per_sample - by_hex[h][0]["adsb:sample_pos"]
                       for ts, h in decoded if len(by_hex.get(h, ())) == 1)
        if not diffs:
            return [h for _, h in decoded], None
        offset = diffs[len(diffs) // 2]
    false, errors, late_copies = [], [], 0
    for ts, h in decoded:
        pos = ts / ticks_per_sample - offset
        best = None
        for a in by_hex.get(h, ()):
            d = abs(pos - a["adsb:sample_pos"])
            if not a["_hit"] and d <= tolerance and (best is None or d < best[0]):
                best = (d, a)
        if best is None:
            false.append(h)
            # A copy of a real message decoded later than it arrived: an echo
            # (multipath) or a second detection of the same reply.
            if any(0 < pos - a["adsb:sample_pos"] < 64 for a in by_hex.get(h, ())):
                late_copies += 1
        else:
            best[1]["_hit"] = True
            errors.append(pos - best[1]["adsb:sample_pos"])
            if matched_pairs is not None:
                matched_pairs.append((ts, best[1]))
    errors.sort()
    timing = {"offset_samples": offset, "matched": len(errors), "late_copies": late_copies,
              "error_p50": errors[len(errors) // 2] if errors else None,
              "error_abs_max": max((abs(e) for e in errors), default=None)}
    return false, timing


def timing_distribution(errors_ns):
    errors = sorted(errors_ns)
    absolute = sorted(abs(error) for error in errors)
    count = len(errors)

    def percentile(q):
        return absolute[math.ceil(q * count) - 1] if count else None

    return {"count": count, "signed_p50_ns": errors[count // 2] if count else None,
            "abs_p50_ns": percentile(0.5), "abs_p99_ns": percentile(0.99),
            "abs_p999_ns": percentile(0.999), "abs_max_ns": percentile(1.0)}


def capture_clock_metrics(truth, decoded, matched_pairs, global_info):
    sample_rate = global_info["core:sample_rate"]
    receiver = global_info.get("adsb:receiver", {})
    rate_ratio = 1 + receiver.get("ppm", 0) * 1e-6
    slope = receiver.get("sample_clock_drift_ppm_per_s", 0) * 1e-6

    def physical_time(nominal_s):
        return 2 * nominal_s / (rate_ratio + math.sqrt(rate_ratio * rate_ratio + 2 * slope * nominal_s))

    # A truth row is a particular emission, even when the same payload repeats.
    order = {id(row): i for i, row in enumerate(sorted(truth, key=lambda a: a["adsb:sample_pos"]))}
    nominal_errors, calibrated_errors, gap_errors = [], [], []
    high_water = -math.inf
    reordered, previous_order = 0, -2
    for ticks, row in matched_pairs:
        nominal = ticks / 12e6
        true_time = row.get("adsb:arrival_s")
        if true_time is None:  # older SigMF captures only recorded the index
            true_time = physical_time(row["adsb:sample_pos"] / sample_rate)
        calibrated_error = (physical_time(nominal) - true_time) * 1e9
        nominal_errors.append((nominal - true_time) * 1e9)
        ordinal = order[id(row)]
        if ordinal == previous_order + 1:
            gap_errors.append(calibrated_error - calibrated_errors[-1])
        calibrated_errors.append(calibrated_error)
        previous_order = ordinal
        # A Beast tick spans this many samples on the nominal recording grid.
        sample = row["adsb:sample_pos"]
        if high_water - sample > sample_rate / 12e6:
            reordered += 1
        high_water = max(high_water, sample)

    return {"origin": "sample_zero", "nominal_timestamp_error": timing_distribution(nominal_errors),
            "calibrated_timestamp_error": timing_distribution(calibrated_errors),
            "calibrated_adjacent_gap_error": timing_distribution(gap_errors),
            "backwards_timestamp_steps": sum(before[0] > after[0] for before, after in zip(decoded, decoded[1:])),
            "reordered_matches": reordered}


def is_ac(a):
    return a["core:label"].startswith("MODE")


def score_ac_by_time(truth, decoded, ticks_per_sample, tolerance=4.0):
    """Mode A/C: (false, wrong, timing). Codes repeat (an aircraft answers
    many interrogations with the same code), so the timestamp offset is the
    densest 0.5-sample bin of all same-code differences within 40 us,
    refined by their median."""
    window = max(100.0, 40e-6 * 12e6 / ticks_per_sample)
    by_hex = collections.defaultdict(list)
    for a in truth:
        a["_hit"] = False
        by_hex[a["adsb:hex"]].append(a)
    for v in by_hex.values():
        v.sort(key=lambda a: a["adsb:sample_pos"])
    positions = sorted((a["adsb:sample_pos"], a) for a in truth)
    keys = [p for p, _ in positions]
    import bisect

    def near(pool_keys, pool, pos, span):
        lo = bisect.bisect_left(pool_keys, pos - span)
        hi = bisect.bisect_right(pool_keys, pos + span)
        return pool[lo:hi]

    hex_keys = {h: [a["adsb:sample_pos"] for a in v] for h, v in by_hex.items()}
    diffs = []
    for ts, h in decoded:
        pos = ts / ticks_per_sample
        for a in near(hex_keys.get(h, []), by_hex.get(h, []), pos, window):
            diffs.append(pos - a["adsb:sample_pos"])
    if not diffs:
        return [h for _, h in decoded], [], None
    bins = collections.Counter(round(d * 2) for d in diffs)
    centre = bins.most_common(1)[0][0] / 2
    close = sorted(d for d in diffs if abs(d - centre) <= tolerance)
    offset = close[len(close) // 2]
    false, wrong, errors = [], [], []
    for ts, h in decoded:
        pos = ts / ticks_per_sample - offset
        best = None
        for a in near(hex_keys.get(h, []), by_hex.get(h, []), pos, tolerance):
            d = abs(pos - a["adsb:sample_pos"])
            if not a["_hit"] and (best is None or d < best[0]):
                best = (d, a)
        if best is not None:
            best[1]["_hit"] = True
            errors.append(pos - best[1]["adsb:sample_pos"])
            continue
        other = [a for _, a in near(keys, positions, pos, tolerance) if not a["_hit"]]
        if other:
            a = min(other, key=lambda a: abs(pos - a["adsb:sample_pos"]))
            a["_wrong"] = True
            wrong.append((h, a["adsb:hex"]))
        else:
            false.append(h)
    errors.sort()
    timing = {"offset_samples": offset, "matched": len(errors),
              "error_p50": errors[len(errors) // 2] if errors else None,
              "error_abs_max": max((abs(e) for e in errors), default=None)}
    return false, wrong, timing


def score_ac_by_hex(truth, decoded):
    false, _ = score_by_hex(truth, decoded)
    return false, [], None


def rate(rows):
    n = len(rows)
    k = sum(1 for a in rows if a["_hit"])
    return k, n, (k / n if n else float("nan"))


def select(truth, kind, lo, hi=None):
    rows = [a for a in truth if a["adsb:snr_db"] >= lo and (hi is None or a["adsb:snr_db"] < hi)]
    if kind == "clean":
        rows = [a for a in rows if not a["adsb:collided"]]
    elif kind == "collided":
        rows = [a for a in rows if a["adsb:collided"]]
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("meta")
    ap.add_argument("decoded")
    ap.add_argument("--json", action="store_true", help="print the summary as JSON")
    ap.add_argument("--clock-metrics", action="store_true",
                    help="fix the Mode S Beast origin at sample zero and report physical clock errors")
    ap.add_argument("--df", type=int, choices=range(32), action="append", metavar="N",
                    help="score only these Mode S downlink formats (repeatable)")
    ap.add_argument("--require", action="append", default=[], help="KIND>=SNR[<SNR]:RATE, false<=N, false17<=N or timing<=SAMPLES")
    args = ap.parse_args()

    meta, truth_all, decoded_all, timed = load(args.meta, args.decoded, empty_is_beast=args.clock_metrics)
    if args.clock_metrics and not timed:
        ap.error("--clock-metrics requires sample-zero Beast timestamps")
    truth = [a for a in truth_all if not is_ac(a)]
    ac_truth = [a for a in truth_all if is_ac(a)]
    decoded = [d for d in decoded_all if len(d[1]) != 4]
    ac_decoded = [d for d in decoded_all if len(d[1]) == 4]
    if args.df:
        truth = [a for a in truth if int(a["adsb:hex"][:2], 16) >> 3 in args.df]
        decoded = [d for d in decoded if int(d[1][:2], 16) >> 3 in args.df]
        ac_truth, ac_decoded = [], []
    if timed:
        ticks = 12e6 / meta["global"]["core:sample_rate"]
        matches = [] if args.clock_metrics else None
        false_hex, timing = score_by_time(truth, decoded, ticks, offset=0.0 if args.clock_metrics else None,
                                         matched_pairs=matches)
    else:
        false_hex, timing = score_by_hex(truth, decoded)
    false = len(false_hex)
    false_by_df = collections.Counter(f"DF{int(h[:2], 16) >> 3}" for h in false_hex)
    seconds = meta["global"].get("adsb:stats", {}).get("samples", 0) / meta["global"]["core:sample_rate"]
    ac = None
    if ac_truth or ac_decoded:
        if timed:
            ac_false, ac_wrong, ac_timing = score_ac_by_time(ac_truth, ac_decoded, ticks)
        else:
            ac_false, ac_wrong, ac_timing = score_ac_by_hex(ac_truth, ac_decoded)
        ac = {"replies": len(ac_truth), "decoded": len(ac_decoded), "matched": sum(1 for a in ac_truth if a["_hit"]),
              "false": len(ac_false), "wrong": len(ac_wrong), "timing": ac_timing, "bands": [], "mode": {},
              "false_per_min": len(ac_false) / seconds * 60 if seconds > 0 else None}
        for lo, hi in BANDS:
            band = [a for a in ac_truth if lo <= a["adsb:snr_db"] < hi]
            row = {"snr_lo": lo, "snr_hi": hi}
            for kind in ("clean", "collided"):
                k, n, _ = rate([a for a in band if a["adsb:collided"] == (kind == "collided")])
                row[kind] = [k, n]
            ac["bands"].append(row)
        for mode in ("A", "C"):
            k, n, _ = rate([a for a in ac_truth if a.get("adsb:mode_ac") == mode])
            ac["mode"][mode] = [k, n]

    summary = {"messages": len(truth), "decoded": len(decoded), "false": false, "matching": "time" if timed else "hex",
               "false_by_df": dict(false_by_df), "timing": timing, "bands": [], "df": {}, "mode_ac": ac}
    if args.clock_metrics:
        summary["capture_clock"] = capture_clock_metrics(truth, decoded, matches, meta["global"])
    for lo, hi in BANDS:
        band = [a for a in truth if lo <= a["adsb:snr_db"] < hi]
        row = {"snr_lo": lo, "snr_hi": hi}
        for kind in ("clean", "collided"):
            rows = [a for a in band if a["adsb:collided"] == (kind == "collided")]
            k, n, _ = rate(rows)
            row[kind] = [k, n]
        summary["bands"].append(row)
    by_df = collections.defaultdict(list)
    for a in truth:
        by_df[a["core:label"]].append(a)
    for df, rows in sorted(by_df.items()):
        k, n, _ = rate(rows)
        summary["df"][df] = [k, n]

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        k, n, r = rate(truth)
        print(f"truth {n} messages, decoded {summary['decoded']} ({k} matched, {false} false; matched by "
              f"{summary['matching']})")
        if timing and timing["matched"]:
            print(f"timing: decoder offset {timing['offset_samples']:.2f} samples, error p50 "
                  f"{timing['error_p50']:+.3f}, max |error| {timing['error_abs_max']:.3f} samples; "
              f"{timing['late_copies']} of the false decodes are late copies of real messages (echoes)")
        if args.clock_metrics:
            clock = summary["capture_clock"]
            for key, label in (("nominal_timestamp_error", "nominal timestamp error"),
                               ("calibrated_timestamp_error", "calibrated timestamp error"),
                               ("calibrated_adjacent_gap_error", "calibrated adjacent gap error")):
                stats = clock[key]
                if stats["count"]:
                    print(f"{label}: p99 abs {stats['abs_p99_ns']:.2f} ns, p99.9 abs {stats['abs_p999_ns']:.2f} ns "
                          f"({stats['count']} observations)")
            print(f"fixed origin: {clock['backwards_timestamp_steps']} backwards timestamp steps, "
                  f"{clock['reordered_matches']} reordered matches")
        print(f"{'SNR dB':>12}  {'clean':>16}  {'collided':>16}")
        for row in summary["bands"]:
            lo, hi = row["snr_lo"], row["snr_hi"]
            label = f"< {hi}" if lo == -99 else (f">= {lo}" if hi == 99 else f"{lo}-{hi}")
            cells = []
            for kind in ("clean", "collided"):
                k, n = row[kind]
                cells.append(f"{k:>6}/{n:<6} {100 * k / n:5.1f}%" if n else f"{'-':>16}")
            print(f"{label:>12}  {cells[0]:>16}  {cells[1]:>16}")
        print("by format: " + ", ".join(f"{df} {k}/{n}" for df, (k, n) in summary["df"].items()))
        if false:
            print("false decodes by format: " + ", ".join(f"{df} {n}" for df, n in sorted(false_by_df.items())))
        if ac:
            fpm = f", {ac['false_per_min']:.1f} false/min" if ac["false_per_min"] is not None else ""
            print(f"Mode A/C: truth {ac['replies']} replies, decoded {ac['decoded']} ({ac['matched']} matched, "
                  f"{ac['wrong']} wrong code, {ac['false']} false{fpm})")
            if ac["timing"] and ac["timing"]["matched"]:
                t = ac["timing"]
                print(f"  timing: decoder offset {t['offset_samples']:.2f} samples, error p50 {t['error_p50']:+.3f}, "
                      f"max |error| {t['error_abs_max']:.3f} samples")
            for row in ac["bands"]:
                lo, hi = row["snr_lo"], row["snr_hi"]
                label = f"< {hi}" if lo == -99 else (f">= {lo}" if hi == 99 else f"{lo}-{hi}")
                cells = []
                for kind in ("clean", "collided"):
                    k, n = row[kind]
                    cells.append(f"{k:>6}/{n:<6} {100 * k / n:5.1f}%" if n else f"{'-':>16}")
                print(f"  {label:>10}  {cells[0]:>16}  {cells[1]:>16}")
            print("  by mode: " + ", ".join(f"{m} {k}/{n}" for m, (k, n) in ac["mode"].items()))

    failed = []
    for rule in args.require:
        m = re.fullmatch(r"false<=(\d+)", rule)
        if m:
            if false > int(m.group(1)):
                failed.append(f"{rule}: {false} false decodes")
            continue
        m = re.fullmatch(r"false17<=(\d+)", rule)
        if m:
            if false_by_df.get("DF17", 0) > int(m.group(1)):
                failed.append(f"{rule}: {false_by_df['DF17']} false DF17 decodes")
            continue
        m = re.fullmatch(r"acwrong<=([\d.]+)", rule)
        if m:
            found = ac["matched"] + ac["wrong"] if ac else 0
            share = ac["wrong"] / found if found else 0.0
            if not ac or share > float(m.group(1)):
                failed.append(f"{rule}: {ac and ac['wrong']} wrong of {found}")
            continue
        m = re.fullmatch(r"acfalse<=(\d+)", rule)
        if m:
            if not ac or ac["false"] > int(m.group(1)):
                failed.append(f"{rule}: {ac and ac['false']} false Mode A/C")
            continue
        m = re.fullmatch(r"acfalsepm<=([\d.]+)", rule)
        if m:
            if not ac or ac["false_per_min"] is None or ac["false_per_min"] > float(m.group(1)):
                failed.append(f"{rule}: {ac and ac['false_per_min']} false Mode A/C per minute")
            continue
        m = re.fullmatch(r"acclean>=(-?[\d.]+)(?:<(-?[\d.]+))?:([\d.]+)", rule)
        if m:
            hi = float(m.group(2)) if m.group(2) else None
            k, n, r = rate(select(ac_truth, "clean", float(m.group(1)), hi))
            if n == 0 or r < float(m.group(3)):
                failed.append(f"{rule}: {k}/{n}")
            continue
        m = re.fullmatch(r"timing<=([\d.]+)", rule)
        if m:
            if not timing or timing["error_abs_max"] is None or timing["error_abs_max"] > float(m.group(1)):
                failed.append(f"{rule}: {timing and timing['error_abs_max']}")
            continue
        m = re.fullmatch(r"(clean|collided|all)>=(-?[\d.]+)(?:<(-?[\d.]+))?:([\d.]+)", rule)
        if not m:
            print(f"bad --require rule: {rule}", file=sys.stderr)
            return 2
        hi = float(m.group(3)) if m.group(3) else None
        k, n, r = rate(select(truth, m.group(1), float(m.group(2)), hi))
        if n == 0 or r < float(m.group(4)):
            failed.append(f"{rule}: {k}/{n}")
    for f in failed:
        print(f"FAIL {f}")
    if args.require and not failed:
        print(f"OK: {len(args.require)} requirement(s) met")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Compare Mode S decoders on the same 2.4 MS/s IQ bytes."""

import argparse
import collections
import concurrent.futures
import json
import math
from pathlib import Path
import re
import shutil
import socket
import statistics
import subprocess
import sys
import threading

from beast_frames import beast_frames


RATE = 2_400_000  # readsb's file input is fixed at this rate
TICKS_PER_SAMPLE = 5
FORMATS = {"cu8": ("UC8", 2), "cs16": ("SC16", 4), "sc16q11": ("SC16Q11", 4)}
READSB_VERSION = "3.16.21"
COUNTS = ("matched", "reference_only", "candidate_only")
SIGNAL_BANDS = ((16, "0–15"), (64, "16–63"), (128, "64–127"), (256, "128–255"))


def load_mode_s(path, df=None, tick_offset=0):
    groups = collections.defaultdict(list)
    for ticks, payload, signal in beast_frames(path.read_bytes()):
        if len(payload) == 4 or (df is not None and int(payload[:2], 16) >> 3 != df):
            continue
        # Both receivers count from the start of the clip. Interpret any
        # timestamp just below 2^48 as a small negative offset at startup.
        ticks = ticks if ticks < 1 << 47 else ticks - (1 << 48)
        groups[payload].append((ticks - tick_offset, signal))
    for rows in groups.values():
        rows.sort()
    return groups


def counts_with_rate(counts):
    row = {key: counts[key] for key in COUNTS}
    total = row["matched"] + row["reference_only"]
    return {**row, "reference_total": total,
            "candidate_total": row["matched"] + row["candidate_only"],
            "reference_frames_recovered": row["matched"] / total if total else None}


def reference_signal_summary(counts):
    row = counts_with_rate(counts)
    del row["candidate_only"], row["candidate_total"]
    return row


def compare(reference, candidate, tolerance, matched_reference=None, *, allow_empty_reference=False):
    if not reference and not allow_empty_reference:
        raise ValueError("the reference emitted no frames in this comparison")
    # Repeated payloads cannot identify a single transmission for alignment.
    deltas = [candidate[payload][0][0] - ref[0][0] for payload, ref in reference.items()
              if len(ref) == 1 and len(candidate.get(payload, ())) == 1]
    offset = statistics.median(deltas) if deltas else 0
    support = sum(abs(delta - offset) <= tolerance for delta in deltas)
    if reference and candidate and (support < 3 or 2 * support <= len(deltas)):
        raise ValueError(f"cannot align clocks: {support}/{len(deltas)} unique payloads support the median offset")

    total = collections.Counter()
    by_df = collections.defaultdict(collections.Counter)
    by_signal = collections.defaultdict(collections.Counter)
    errors = []
    for payload in reference.keys() | candidate.keys():
        ref, cand = reference.get(payload, ()), candidate.get(payload, ())
        df = int(payload[:2], 16) >> 3
        i = j = 0
        matches = 0

        def count_reference(key, signal):
            total[key] += 1
            by_df[df][key] += 1
            band = next(label for upper, label in SIGNAL_BANDS if signal < upper)
            by_signal[band][key] += 1

        while i < len(ref) and j < len(cand):
            error = cand[j][0] - offset - ref[i][0]
            if error < -tolerance:
                j += 1
            elif error > tolerance:
                count_reference("reference_only", ref[i][1])
                i += 1
            else:
                # Earliest feasible match on both sides preserves the maximum
                # number of one-to-one pairs for this payload.
                count_reference("matched", ref[i][1])
                errors.append(error)
                if matched_reference is not None:
                    matched_reference.add((payload, i))
                matches += 1
                i += 1
                j += 1
        for _, signal in ref[i:]:
            count_reference("reference_only", signal)
        extras = len(cand) - matches
        total["candidate_only"] += extras
        by_df[df]["candidate_only"] += extras

    return {
        **counts_with_rate(total),
        "alignment": {"offset_samples": offset / TICKS_PER_SAMPLE if reference and candidate else None,
                      "unique_payloads": len(deltas), "supporting_payloads": support,
                      "tolerance_samples": tolerance / TICKS_PER_SAMPLE,
                      "max_abs_error_samples": max(map(abs, errors)) / TICKS_PER_SAMPLE if errors else None},
        "by_df": {str(df): counts_with_rate(counts) for df, counts in sorted(by_df.items())},
        "by_readsb_signal_byte": {
            band: reference_signal_summary(by_signal[band]) for _, band in SIGNAL_BANDS
        },
    }


def capture_readsb(command, samples, beast_path, log_path, sample_count, iq_format):
    ready = threading.Event()
    stride = FORMATS[iq_format][1]
    # File playback advances readsb's network timers using sample time.
    # Let its Beast connector start and flush outside the measured clip.
    padding_samples = RATE // 2
    silence = bytes([127 if iq_format == "cu8" else 0]) * (padding_samples * stride)

    def feed(stdin):
        with stdin, samples.open("rb") as source:
            stdin.write(silence)
            if not ready.wait(timeout=35):
                raise ValueError("readsb's Beast output did not connect")
            shutil.copyfileobj(source, stdin, 1 << 20)
            stdin.write(silence)

    with socket.socket() as listener, log_path.open("wb") as log:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(15)
        command = [*command, "--net-connector", f"127.0.0.1,{listener.getsockname()[1]},beast_out"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log, stderr=log)
            feeding = executor.submit(feed, proc.stdin)
            try:
                # TCP accept can precede readsb registering the connection.
                # Its initial Beast heartbeat confirms the writer is ready.
                try:
                    conn, _ = listener.accept()
                except TimeoutError as error:
                    raise ValueError(f"readsb's Beast output did not connect (see {log_path})") from error
                with conn, conn.makefile("rb") as stream, beast_path.open("wb") as out:
                    conn.settimeout(15)
                    first = stream.read(1)
                    if not first:
                        raise ValueError(f"readsb disconnected before its Beast output was ready (see {log_path})")
                    out.write(first)
                    conn.settimeout(120)
                    ready.set()
                    shutil.copyfileobj(stream, out, 1 << 20)
                    feeding.result(timeout=15)
                status = proc.wait(timeout=15)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                ready.set()
    # This version can report an abnormal exit at file EOF. Require its
    # exit statistics to prove it consumed the whole input and forwarded
    # every accepted Mode S message before trusting the denominator.
    log_text = log_path.read_text(errors="replace")
    processed = re.search(r"^\s*(\d+) samples processed$", log_text, re.MULTILINE)
    usable = re.search(r"^(\d+) total usable messages$", log_text, re.MULTILINE)
    reference = load_mode_s(beast_path, tick_offset=padding_samples * TICKS_PER_SAMPLE)
    emitted = sum(len(rows) for rows in reference.values())
    if (status not in (0, 1) or not processed or int(processed[1]) != sample_count + 2 * padding_samples
            or not usable or int(usable[1]) != emitted):
        raise ValueError(f"readsb did not deliver a complete comparison stream (see {log_path})")
    return reference, {"readsb_command": command, "readsb_padding_samples_each_end": padding_samples,
                       "readsb_exit_status": status}


def write_window(path, dest, start, size):
    with path.open("rb") as source, dest.open("xb") as out:
        source.seek(start)
        while size:
            chunk = source.read(min(size, 1 << 20))
            if not chunk:
                raise ValueError("IQ file was truncated while extracting the window")
            out.write(chunk)
            size -= len(chunk)


def summary_table(report):
    def row(label, counts):
        recall = counts["reference_frames_recovered"]
        rate = f"{recall:.2%}" if recall is not None else "—"
        extras = counts.get("candidate_only")
        extra_text = f"{extras:,}" if extras is not None else "—"
        return (f"| {label} | {counts['reference_total']:,} | {counts['matched']:,} | "
                f"{counts['reference_only']:,} | {extra_text} | {rate} |")

    ours = report["ours_vs_readsb"]
    lines = ["| Comparison | readsb | Matched | readsb only | Candidate only | readsb frames recovered |",
             "|---|---:|---:|---:|---:|---:|",
             row("C++ overall", ours)]
    if "matlab_vs_readsb_df17" in report:
        lines.append(row("MATLAB DF17", report["matlab_vs_readsb_df17"]))
    lines.extend(row(f"C++ DF{df}", counts) for df, counts in ours["by_df"].items())
    lines.extend(row(f"C++ readsb signal byte {band}", counts)
                 for band, counts in ours["by_readsb_signal_byte"].items())
    if "df17_overlap" in report:
        overlap = report["df17_overlap"]
        lines.extend(("", "Of the readsb DF17 frames, "
                      f"{overlap['both']:,} matched both, {overlap['cpp_only']:,} matched only C++, "
                      f"{overlap['matlab_only']:,} matched only MATLAB, and "
                      f"{overlap['neither']:,} matched neither."))
    return "\n".join(lines) + "\n"


def run(args):
    source = args.input.resolve(strict=True)
    if not source.is_file():
        raise ValueError("IQ input must be a regular file")
    readsb_format, stride = FORMATS[args.format]
    available, remainder = divmod(source.stat().st_size, stride)
    start = round(args.start * RATE)
    size = available - start if args.duration is None else round(args.duration * RATE)
    if remainder or start < 0 or size <= 0 or start + size > available:
        raise ValueError("window must contain a positive number of whole samples inside the input file")
    version = subprocess.check_output([args.readsb, "--version"], stderr=subprocess.STDOUT, text=True, timeout=15).strip()
    if not re.search(rf"\b{re.escape(READSB_VERSION)}\b", version):
        raise ValueError(f"expected readsb {READSB_VERSION}, got {version!r}")
    demod_format = args.format
    if args.format == "sc16q11":
        help_text = subprocess.check_output([args.demod, "--help"], stderr=subprocess.STDOUT, text=True, timeout=15)
        if "sc16q11" not in help_text:
            # main predates the dedicated format. Both use the same stored
            # signed words; cs16 uses a different amplitude normalization.
            demod_format = "cs16"
            print("adsb-demod lacks sc16q11; using cs16 on the same bytes. Signal bands use readsb only.",
                  file=sys.stderr)

    out = args.out.resolve()
    out.mkdir(parents=True)  # refuse to overwrite any previous run or input
    samples = source
    if start or size != available:
        samples = out / "window.iq"
        write_window(source, samples, start * stride, size * stride)
    ref_path, cand_path = out / "readsb.beast", out / "ours.beast"
    # With repairs disabled, verbatim output forwards accepted frames as-is,
    # including first replies that readsb would normally suppress.
    reference, readsb_run = capture_readsb(
        [args.readsb, "--device-type", "ifile", "--ifile", "-", "--iformat", readsb_format,
         "--no-fix", "--net", "--net-verbatim", "--quiet", "--stats"],
        samples, ref_path, out / "readsb.log", size, args.format)
    demod_command = [args.demod, str(samples), "--format", demod_format, "--rate", str(RATE),
                     "--beast", str(cand_path)]
    with (out / "demod.log").open("wb") as log:
        subprocess.run(demod_command, stdout=log, stderr=log, check=True)
    tolerance = args.tolerance_samples * TICKS_PER_SAMPLE
    cpp_matches = set() if args.matlab_beast else None
    ours = compare(reference, load_mode_s(cand_path), tolerance, cpp_matches)
    report = {
        "input": str(source), "iq_format": args.format, "demod_format": demod_format,
        "sample_rate_hz": RATE, "start_sample": start, "sample_count": size,
        "readsb_version": version, "demod_command": demod_command, **readsb_run,
        "minimum_reference_recall": args.min_recall, "ours_vs_readsb": ours,
    }
    if args.matlab_beast:
        df17 = {payload: rows for payload, rows in reference.items() if int(payload[:2], 16) >> 3 == 17}
        matlab_matches = set()
        matlab = compare(df17, load_mode_s(args.matlab_beast, df=17), tolerance, matlab_matches,
                         allow_empty_reference=True)
        report["matlab_vs_readsb_df17"] = matlab
        both = len(cpp_matches & matlab_matches)
        cpp_count = ours["by_df"].get("17", {}).get("matched", 0)
        report["df17_overlap"] = {"both": both, "cpp_only": cpp_count - both,
                                  "matlab_only": matlab["matched"] - both,
                                  "neither": matlab["reference_total"] - cpp_count - matlab["matched"] + both}
    (out / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    (out / "comparison.md").write_text(summary_table(report))
    for label, row in (("C++ vs readsb", ours), ("MATLAB vs readsb DF17", report.get("matlab_vs_readsb_df17"))):
        if row is None:
            continue
        if row["reference_total"]:
            print(f"{label}: {row['matched']:,}/{row['reference_total']:,} readsb frames "
                  f"recovered ({row['reference_frames_recovered']:.2%}), "
                  f"{row['candidate_only']:,} candidate-only")
        else:
            print(f"{label}: no readsb DF17 frames in this window, {row['candidate_only']:,} candidate-only")
    print(f"Report: {out / 'comparison.json'}")
    return 0 if ours["reference_frames_recovered"] >= args.min_recall else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="raw, interleaved IQ data at 2.4 MS/s")
    parser.add_argument("--format", choices=FORMATS, required=True)
    parser.add_argument("--demod", required=True, help="path to adsb-demod")
    parser.add_argument("--readsb", required=True, help=f"path to readsb {READSB_VERSION}")
    parser.add_argument("--out", required=True, type=Path, help="new directory for Beast outputs, logs and JSON")
    parser.add_argument("--start", type=float, default=0, help="start of the window in seconds")
    parser.add_argument("--duration", type=float, help="window length in seconds (default: to EOF)")
    parser.add_argument("--min-recall", type=float, default=0.90, help="minimum fraction of readsb frames recovered")
    parser.add_argument("--tolerance-samples", type=float, default=4.0, help="match tolerance after clock alignment")
    parser.add_argument("--matlab-beast", type=Path, help="optional MATLAB Beast output from the same window")
    args = parser.parse_args()
    if not (math.isfinite(args.start) and args.start >= 0 and
            (args.duration is None or math.isfinite(args.duration) and args.duration > 0) and
            0 <= args.min_recall <= 1 and math.isfinite(args.tolerance_samples) and args.tolerance_samples > 0):
        parser.error("expected a valid start, duration, minimum recall and timestamp tolerance")
    try:
        return run(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    sys.exit(main())

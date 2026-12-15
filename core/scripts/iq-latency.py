#!/usr/bin/env python3
"""Sample-to-wire latency of the live IQ pipeline on a recording.

Plays the first SECONDS of an IQ recording into `adsb-live --iq -` at real
time (like a receiver delivering USB transfers), publishes the feed to a
local subscriber (`adsb-feed-cli`), and reports per block size:

  * last sample -> packet sent: from the moment the radio has a frame's last
    sample (the arrival time of the block that holds it) until the feed
    datagram carrying the update has been handed to the kernel. adsb-live
    runs with --batch-us 0, so its "last sample -> state" histogram stops
    after sendto();
  * publish -> applied: the subscriber's side (same host);
  * a model: half a block of waiting plus demodulating one whole block, with
    the demodulator's speed taken from an unpaced run on the same samples.

Runs are alternated round by round (the block order rotates), and each run's
reader lateness is kept: when the reader itself fell behind its schedule by
more than --stall-ms the whole process was held up (another process, the OS),
and that run's tail values say more about the host than about the pipeline.

    core/scripts/iq-latency.py BUILD_DIR IQ [--format F] [--rate HZ] [--seconds S]
                               [--blocks 4096,16384,65536] [--rounds N] [--out DIR]

IQ is a raw file (give --format, --rate) or a .sigmf-meta/.sigmf-data pair.
Every run reads exactly the same samples (the first SECONDS), so frame counts
are comparable. The printed table is also written to OUT/summary.json and
OUT/summary.md, with every run's adsb-live and subscriber output.
"""

import argparse
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

BYTES_PER_SAMPLE = {"cu8": 2, "cs8": 2, "cs16": 4, "sc16q11": 4, "cf32": 8}
SIGMF_FORMAT = {"cu8": "cu8", "ci8": "cs8", "ci16_le": "cs16", "cf32_le": "cf32"}

HIST = re.compile(r"p50\s+(\d+)\s+p99\s+(\d+)\s+p99\.9\s+(\d+)\s+max\s+(\d+)")


def input_of(path, fmt, rate):
    """(data file, format, sample rate) for a raw file or a SigMF pair."""
    p = Path(path)
    if p.suffix in (".sigmf-meta", ".sigmf-data"):
        meta = json.loads(p.with_suffix(".sigmf-meta").read_text())["global"]
        dt = meta.get("core:datatype", "")
        if dt not in SIGMF_FORMAT and not fmt:
            sys.exit(f"iq-latency: SigMF datatype {dt!r} not supported (give --format)")
        return p.with_suffix(".sigmf-data"), fmt or SIGMF_FORMAT[dt], rate or float(meta["core:sample_rate"])
    if not fmt:
        sys.exit("iq-latency: a raw IQ file needs --format (cu8, cs8, cs16, sc16q11, cf32)")
    return p, fmt, rate or 2.4e6


def parse_live(text):
    out = {}
    m = re.search(r"^iq\s+(\d+) blocks \((\d+) samples.*?(\d+) blocks dropped.*?max lateness ([\d.]+) ms", text, re.M)
    if m:
        out.update(blocks=int(m[1]), samples=int(m[2]), dropped=int(m[3]), lateness_ms=float(m[4]))
    m = re.search(r"^demod\s+(\d+) frames", text, re.M)
    if m:
        out["frames"] = int(m[1])
    m = re.search(r"^feed .*?(\d+) messages in (\d+) datagrams", text, re.M)
    if m:
        out.update(messages=int(m[1]), datagrams=int(m[2]))
    for line in text.splitlines():
        if "last sample -> state" in line and (h := HIST.search(line)):
            out["s2w"] = [int(x) for x in h.groups()]
    m = re.search(r"^book digest (\S+)", text, re.M)
    if m:
        out["book"] = m[1]
    return out


def parse_sub(text):
    out = {}
    for line in text.splitlines():
        if line.startswith("latency") and (h := HIST.search(line)):
            out["sub"] = [int(x) for x in h.groups()]
    m = re.search(r"^book digest (\S+)", text, re.M)
    if m:
        out["book"] = m[1]
    return out


def head_into(data, nbytes, proc):
    """Copies the first nbytes of data into proc's stdin (pacing is adsb-live's)."""
    with open(data, "rb") as f:
        left = nbytes
        while left > 0:
            chunk = f.read(min(left, 1 << 20))
            if not chunk:
                break
            try:
                proc.stdin.write(chunk)
            except BrokenPipeError:
                break
            left -= len(chunk)
    try:
        proc.stdin.close()
    except BrokenPipeError:
        pass


def run_paced(a, data, fmt, rate, nbytes, block, work, name):
    port = random.randrange(20000, 30000, 3)  # below every ephemeral range
    live_cmd = [f"{a.build}/tools/adsb-live", "--iq", "-", "--iq-format", fmt, "--iq-rate", repr(rate),
                "--iq-block", str(block), "--stats-every", "0", "--quiet",
                "--publish", f"127.0.0.1:{port}", "--retransmit-port", str(port + 1),
                "--snapshot-port", str(port + 2), "--batch-us", "0"] + (["--cpus", a.cpus] if a.cpus else [])
    sub_cmd = [f"{a.build}/tools/adsb-feed-cli", "--feed", f"127.0.0.1:{port}",
               "--retransmit", f"127.0.0.1:{port + 1}", "--snapshot", f"127.0.0.1:{port + 2}",
               "--until-end", "--duration", str(int(a.seconds) + 60), "--quiet"]
    with open(work / f"{name}.live.txt", "w") as lo, open(work / f"{name}.sub.txt", "w") as so:
        live = subprocess.Popen(live_cmd, stdin=subprocess.PIPE, stdout=lo, stderr=subprocess.STDOUT)
        # Samples flow from the start (a pause would count as reader lateness);
        # the subscriber joins once the publisher's sockets exist, by snapshot.
        feeder = threading.Thread(target=head_into, args=(data, nbytes, live))
        feeder.start()
        time.sleep(0.3)
        sub = subprocess.Popen(sub_cmd, stdout=so, stderr=subprocess.STDOUT)
        feeder.join()
        live_rc = live.wait()
        try:
            sub.wait(timeout=60)
        except subprocess.TimeoutExpired:
            sub.kill()
            sub.wait()
    r = parse_live((work / f"{name}.live.txt").read_text())
    s = parse_sub((work / f"{name}.sub.txt").read_text())
    r.update(name=name, block=block, live_rc=live_rc, sub_rc=sub.returncode, sub=s.get("sub"),
             books_equal=bool(r.get("book")) and r.get("book") == s.get("book"))
    return r


def run_unpaced(a, data, fmt, rate, nbytes, work):
    cmd = [f"{a.build}/tools/adsb-live", "--iq", "-", "--iq-format", fmt, "--iq-rate", repr(rate),
           "--iq-speed", "0", "--stats-every", "0", "--quiet"]
    with open(work / "unpaced.live.txt", "w") as lo:
        t0 = time.monotonic()
        live = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=lo, stderr=subprocess.STDOUT)
        head_into(data, nbytes, live)
        rc = live.wait()
        wall = time.monotonic() - t0
    r = parse_live((work / "unpaced.live.txt").read_text())
    r.update(wall_s=wall, live_rc=rc)
    r["ns_per_sample"] = wall * 1e9 / r["samples"] if r.get("samples") else None
    return r


def ms(ns):
    return f"{ns / 1e6:.2f}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("build", help="core build directory with tools/adsb-live and tools/adsb-feed-cli")
    ap.add_argument("iq", help="raw IQ file or .sigmf-meta")
    ap.add_argument("--format", help="cu8 | cs8 | cs16 | sc16q11 | cf32 (raw input)")
    ap.add_argument("--rate", type=float, help="sample rate in Hz (raw input; default 2.4e6)")
    ap.add_argument("--seconds", type=float, default=120, help="seconds of IQ per run (default 120)")
    ap.add_argument("--blocks", default="4096,16384,65536", help="block sizes in samples (default 4096,16384,65536)")
    ap.add_argument("--rounds", type=int, default=3, help="runs per block size, alternated (default 3)")
    ap.add_argument("--stall-ms", type=float, default=25, help="reader lateness that marks a host stall (default 25)")
    ap.add_argument("--cpus", help="adsb-live --cpus I,S (Linux): pin ingest and state threads")
    ap.add_argument("--out", help="keep every run's output here (default: a temporary directory, deleted)")
    a = ap.parse_args(argv)

    data, fmt, rate = input_of(a.iq, a.format, a.rate)
    if fmt not in BYTES_PER_SAMPLE:
        sys.exit(f"iq-latency: unknown format {fmt}")
    blocks = [int(b) for b in a.blocks.split(",")]
    if a.rounds < 1 or a.seconds <= 0 or any(b < 1024 for b in blocks):
        sys.exit("iq-latency: --rounds >= 1, --seconds > 0, blocks >= 1024 samples")
    for tool in ("adsb-live", "adsb-feed-cli"):
        if not os.access(f"{a.build}/tools/{tool}", os.X_OK):
            sys.exit(f"iq-latency: missing {a.build}/tools/{tool}")
    samples = int(a.seconds * rate)
    nbytes = samples * BYTES_PER_SAMPLE[fmt]
    if data.stat().st_size < nbytes:
        sys.exit(f"iq-latency: {data} holds less than {a.seconds} s of {fmt} at {rate:g} S/s")

    work = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="iq-latency-"))
    work.mkdir(parents=True, exist_ok=True)
    try:
        print(f"input    {data} ({fmt}, {rate / 1e6:.3f} MS/s), first {a.seconds:g} s, "
              f"{a.rounds} round(s) x blocks {blocks}")
        runs = []
        for rnd in range(a.rounds):
            order = blocks[rnd % len(blocks):] + blocks[:rnd % len(blocks)]
            for b in order:
                r = run_paced(a, data, fmt, rate, nbytes, b, work, f"r{rnd + 1}_b{b}")
                r["stall"] = r.get("lateness_ms", 0) > a.stall_ms
                runs.append(r)
                s = r.get("s2w") or [0, 0, 0, 0]
                print(f"round {rnd + 1} block {b:>6}: p50 {ms(s[0])} p99 {ms(s[1])} p99.9 {ms(s[2])} "
                      f"max {ms(s[3])} ms; reader lateness {r.get('lateness_ms', 0):.1f} ms"
                      f"{' (STALL)' if r['stall'] else ''}; dropped {r.get('dropped')} of {r.get('blocks')} "
                      f"blocks; books {'equal' if r['books_equal'] else 'DIFFER'}")
        # The unpaced run (demodulator speed, for the model) comes last: run
        # first, its burst of load kept stalling the first paced run.
        unp = run_unpaced(a, data, fmt, rate, nbytes, work)
        if unp.get("ns_per_sample"):
            print(f"unpaced  {unp.get('frames')} frames, {unp['wall_s']:.2f} s wall, "
                  f"{unp['ns_per_sample']:.1f} ns/sample ({a.seconds / unp['wall_s']:.1f}x real time)")

        missing = [r["name"] for r in runs if not r.get("s2w") or "lateness_ms" not in r] + ([] if unp.get("samples") else ["unpaced"])
        if missing:  # adsb-live failed, or its report changed and the parser no longer matches
            print(f"iq-latency: no latency or sample count in the output of: {', '.join(missing)} "
                  f"(see {work if a.out else 'the outputs; rerun with --out DIR'})", file=sys.stderr)
            return 1
        rows = []
        for b in blocks:
            rs = [r for r in runs if r["block"] == b and r.get("s2w")]
            clean = [r for r in rs if not r["stall"]]
            block_ms = b / rate * 1e3
            model = block_ms / 2 + (unp["ns_per_sample"] or 0) * b / 1e6
            p50s = [r["s2w"][0] for r in rs]
            tails = clean or []
            rows.append({
                "block": b, "block_ms": block_ms, "runs": len(rs), "stalled_runs": len(rs) - len(clean),
                "p50_ms": statistics.median(p50s) / 1e6, "p50_min_ms": min(p50s) / 1e6, "p50_max_ms": max(p50s) / 1e6,
                "p99_ms": statistics.median(r["s2w"][1] for r in rs) / 1e6,
                "p999_ms_clean": statistics.median(r["s2w"][2] for r in tails) / 1e6 if tails else None,
                "max_ms_clean": max(r["s2w"][3] for r in tails) / 1e6 if tails else None,
                "model_ms": model,
                "sub_p50_us": statistics.median(r["sub"][0] for r in rs if r.get("sub")) / 1e3
                if any(r.get("sub") for r in rs) else None,
                "dropped_blocks": sum(r.get("dropped", 0) for r in rs),
                "total_blocks": sum(r.get("blocks", 0) for r in rs),
                "books_equal": all(r["books_equal"] for r in rs),
                "frames": [r.get("frames") for r in rs],
            })

        lines = ["| Block | Last sample -> packet sent, p50 (min-max) | p99 | p99.9 / max, runs without a stall "
                 "| Model: half block + demod of a block | Subscriber p50 | Blocks dropped | Books equal |",
                 "|---|---|---|---|---|---|---|---|"]
        for w in rows:
            tail = (f"{w['p999_ms_clean']:.2f} / {w['max_ms_clean']:.2f} ms" if w["p999_ms_clean"] is not None
                    else "all runs stalled")
            lines.append(
                f"| {w['block']} ({w['block_ms']:.1f} ms) | {w['p50_ms']:.2f} ms ({w['p50_min_ms']:.2f}-"
                f"{w['p50_max_ms']:.2f}) | {w['p99_ms']:.2f} ms | {tail} ({w['runs'] - w['stalled_runs']} of "
                f"{w['runs']}) | {w['model_ms']:.2f} ms | "
                f"{'%.0f us' % w['sub_p50_us'] if w['sub_p50_us'] is not None else '-'} | "
                f"{w['dropped_blocks']} of {w['total_blocks']} | {'yes' if w['books_equal'] else 'NO'} |")
        table = "\n".join(lines)
        print()
        print(table)
        summary = {"input": str(data), "format": fmt, "rate": rate, "seconds": a.seconds, "rounds": a.rounds,
                   "stall_ms": a.stall_ms, "unpaced": unp, "rows": rows, "runs": runs}
        (work / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        (work / "summary.md").write_text(table + "\n")
        if a.out:
            print(f"\noutputs  {work}")
        bad = [r["name"] for r in runs if r.get("live_rc") or not r.get("s2w") or not r["books_equal"]]
        if unp.get("live_rc") or bad:
            print(f"iq-latency: failed runs: {', '.join(bad) or 'unpaced'}", file=sys.stderr)
            return 1
        return 0
    finally:
        if not a.out:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

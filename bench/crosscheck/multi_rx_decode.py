#!/usr/bin/env python3
"""Decode simultaneous recordings with every method multi_rx_table.py compares.

For each RX:FORMAT:FILE recording (2.4 MS/s IQ, read in place, never copied):
adsb-demod --weak-bits 0/1/2 (w0, w1, w2), adsb-sic (sic), adsb-sic --erasures
(sicer), and, with --readsb, readsb --no-fix --net-verbatim (rsnofix) and
readsb default (rsfix). readsb is fed through compare-iq.py's capture helper
(streamed on stdin, half a second of silence at each end) and its frames are
written as 'SECONDS HEX' text. Outputs go to OUT/{rx}_{method}.beast|.txt
and the matching multi_rx_table.py command is printed.
"""

import argparse
import concurrent.futures
import importlib.util
import re
from pathlib import Path
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "core" / "scripts"
sys.path.insert(0, str(SCRIPTS))

FORMATS = ("cu8", "cs8", "cs16", "sc16q11", "cf32")
OURS = {"w0": ("adsb-demod", ["--weak-bits", "0"]), "w1": ("adsb-demod", ["--weak-bits", "1"]),
        "w2": ("adsb-demod", ["--weak-bits", "2"]), "sic": ("adsb-sic", []),
        "sicer": ("adsb-sic", ["--erasures"])}
READSB = {"rsnofix": ["--no-fix", "--net-verbatim"], "rsfix": []}
LABELS = {"w0": "adsb-demod, weak bits 0", "w1": "adsb-demod, weak bits 1 (default)",
          "w2": "adsb-demod, weak bits 2", "sic": "adsb-sic", "sicer": "adsb-sic --erasures",
          "rsnofix": "readsb --no-fix", "rsfix": "readsb default"}


def load_compare_iq():
    spec = importlib.util.spec_from_file_location("compare_iq", SCRIPTS / "compare-iq.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse_recording(spec):
    parts = spec.split(":", 2)
    if len(parts) != 3 or not all(parts) or parts[1] not in FORMATS:
        raise argparse.ArgumentTypeError(f"expected RX:FORMAT:FILE with FORMAT in {FORMATS}, got {spec!r}")
    return parts[0], parts[1], Path(parts[2])


def run_ours(tools, rx, fmt, rec, method, out_dir, rate):
    tool, extra = OURS[method]
    beast = out_dir / f"{rx}_{method}.beast"
    log = out_dir / f"{rx}_{method}.log"
    cmd = [str(tools / tool), str(rec), "--format", fmt, "--rate", str(rate), *extra, "--beast", str(beast)]
    with log.open("wb") as err:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=err, check=True)
    return beast


def run_readsb(ciq, readsb, rx, fmt, rec, method, out_dir):
    if fmt not in ciq.FORMATS:
        raise ValueError(f"readsb file input does not take {fmt}")
    stride = ciq.FORMATS[fmt][1]
    n = rec.stat().st_size // stride
    cmd = [readsb, "--device-type", "ifile", "--ifile", "-", "--iformat", ciq.FORMATS[fmt][0],
           *READSB[method], "--net", "--quiet", "--stats"]
    raw, log = out_dir / f"{rx}_{method}.raw.beast", out_dir / f"{rx}_{method}.log"
    try:
        ref, _ = ciq.capture_readsb(cmd, rec, raw, log, n, fmt)
    except ValueError:
        # capture_readsb also requires every usable message to be forwarded.
        # Without --net-verbatim readsb forwards a few less than it counts
        # (seen on synthetic IQ), so for that mode accept a stream that
        # covered every sample and say how many are missing.
        if READSB[method] or not raw.exists():
            raise
        text = log.read_text(errors="replace")
        processed = re.search(r"^\s*(\d+) samples processed$", text, re.MULTILINE)
        usable = re.search(r"^(\d+) total usable messages$", text, re.MULTILINE)
        pad = ciq.RATE // 2
        if not processed or int(processed[1]) != n + 2 * pad or not usable:
            raise
        ref = ciq.load_mode_s(raw, tick_offset=pad * ciq.TICKS_PER_SAMPLE)
        emitted = sum(len(rows) for rows in ref.values())
        print(f"{rx} {method}: readsb forwarded {emitted} of {usable[1]} usable messages", file=sys.stderr)
    txt = out_dir / f"{rx}_{method}.txt"
    with txt.open("w") as out:
        for payload, rows in ref.items():
            for ticks, _ in rows:
                out.write(f"{ticks / 12e6:.9f} {payload}\n")
    return txt


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("recordings", nargs="+", type=parse_recording, metavar="RX:FORMAT:FILE")
    ap.add_argument("--out", type=Path, required=True, help="output directory (created)")
    ap.add_argument("--build", type=Path, default=ROOT / "core" / "build" / "release")
    ap.add_argument("--readsb", help="readsb v3.16.21 binary (readsb methods are skipped without it)")
    ap.add_argument("--rate", type=int, default=2_400_000)
    ap.add_argument("--methods", default=",".join([*OURS, *READSB]), help="comma list (default all)")
    ap.add_argument("--jobs", type=int, default=1, help="decoder runs in parallel")
    ap.add_argument("--ref", default=None, help="reference for the printed table command (default FIRST_RX:w1, or its first method)")
    args = ap.parse_args(argv)
    methods = args.methods.split(",")
    unknown = [m for m in methods if m not in OURS and m not in READSB]
    if unknown:
        ap.error(f"unknown methods {unknown}")
    if args.readsb is None:
        methods = [m for m in methods if m in OURS]
    if any(m in READSB for m in methods) and args.rate != 2_400_000:
        ap.error("readsb file input is fixed at 2.4 MS/s")
    tools = args.build / "tools"
    for rx, _, rec in args.recordings:
        if not rec.is_file():
            ap.error(f"{rx}: no such recording {rec}")
    args.out.mkdir(parents=True, exist_ok=True)
    ciq = load_compare_iq() if any(m in READSB for m in methods) else None

    jobs = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for rx, fmt, rec in args.recordings:
            for m in methods:
                if m in OURS:
                    fut = pool.submit(run_ours, tools, rx, fmt, rec, m, args.out, args.rate)
                else:
                    fut = pool.submit(run_readsb, ciq, args.readsb, rx, fmt, rec, m, args.out)
                jobs[fut] = (rx, m)
        outputs, failed = {}, False
        for fut in concurrent.futures.as_completed(jobs):
            rx, m = jobs[fut]
            try:
                outputs[(rx, m)] = fut.result()
                print(f"{rx} {m}: {outputs[(rx, m)]}", file=sys.stderr, flush=True)
            except (subprocess.CalledProcessError, ValueError, OSError) as e:
                failed = True
                print(f"{rx} {m}: FAILED: {e}", file=sys.stderr, flush=True)
    if failed:
        return 1
    ref = args.ref or f"{args.recordings[0][0]}:{'w1' if 'w1' in methods else methods[0]}"
    cmd = [sys.executable, str(Path(__file__).with_name("multi_rx_table.py"))]
    for rx, _, _ in args.recordings:
        cmd += [f"{rx}:{m}:{outputs[(rx, m)]}" for m in methods]
    cmd += ["--ref", ref]
    cmd += [f"--label={m}={LABELS[m]}" for m in methods]
    print(shlex.join(cmd))
    return 0


if __name__ == "__main__":
    sys.exit(main())

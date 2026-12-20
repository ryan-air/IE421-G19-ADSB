#!/usr/bin/env python3
"""Tables for REPORT.md from one bench/lab/run.sh result.

    python3 bench/lab/analyze.py RUN.tar.gz          # the archive copied back from the host
    python3 bench/lab/analyze.py bench/lab/runs/RUN  # or the results directory
    python3 bench/lab/analyze.py RUN.tar.gz --json   # the parsed numbers as JSON

Prints one Markdown section per REPORT.md `TODO (benchmark host)` that the run
can fill, with the numbers in the report's own table layout, then a list of the
TODOs and whether this run filled them. The archive is read in memory (nothing
is extracted). Standard library only.

Trust: a paced replay's "release lag" p99 above 1 ms means the host held the
threads up (the same threshold as bench/legacy/analyze.py); tail values (p99
and above) of that run are marked unreliable. A --quick run is marked as a
smoke test, not report numbers.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import tarfile

STALL_NS = 1_000_000  # release lag p99 above this: host stall, tails unreliable

# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def load_run(path: str) -> dict[str, str]:
    """Text files of a run, keyed by path relative to the run directory."""
    files: dict[str, str] = {}
    if os.path.isdir(path):
        for base, _, names in os.walk(path):
            for n in names:
                full = os.path.join(base, n)
                if os.path.getsize(full) > 64 << 20 or n.endswith(".sigmf-data"):
                    continue
                with open(full, "rb") as f:
                    files[os.path.relpath(full, path).replace(os.sep, "/")] = f.read().decode("utf-8", "replace")
        return files
    with tarfile.open(path, "r:*") as tar:
        for m in tar.getmembers():
            if not m.isfile() or m.size > 64 << 20 or m.name.endswith(".sigmf-data"):
                continue
            parts = m.name.split("/", 1)  # drop the run directory's own name
            name = parts[1] if len(parts) == 2 else parts[0]
            data = tar.extractfile(m)
            if data is not None:
                files[name] = data.read().decode("utf-8", "replace")
    return files


def sections(log: str) -> list[tuple[str, str]]:
    """Split a step log at its '## ' headers: [(header, body)]."""
    out: list[tuple[str, list[str]]] = [("", [])]
    for line in log.splitlines():
        if line.startswith("## "):
            out.append((line[3:].strip(), []))
        else:
            out[-1][1].append(line)
    return [(h, "\n".join(b)) for h, b in out]


# ---------------------------------------------------------------------------
# Parsers for the tools' report lines
# ---------------------------------------------------------------------------

HIST_RE = re.compile(r"^\s*(?P<name>[a-z+ >\-]+?)\s+p50\s+(?P<p50>\d+)\s+p99\s+(?P<p99>\d+)\s+p99\.9\s+(?P<p999>\d+)"
                     r"(?:\s+p99\.99\s+(?P<p9999>\d+))?\s+max\s+(?P<max>\d+)\s+ns")


def parse_hists(text: str) -> dict[str, dict[str, int]]:
    """'  name  p50 N  p99 N  p99.9 N [p99.99 N]  max N ns' lines (adsb-replay, adsb-live)."""
    out = {}
    for line in text.splitlines():
        m = HIST_RE.match(line)
        if m:
            out[m.group("name").strip()] = {k: int(v) for k, v in m.groupdict().items() if k != "name" and v is not None}
    return out


def parse_replay(text: str) -> dict:
    """adsb-replay output: throughput and, for --pipeline, its histograms."""
    r: dict = {}
    m = re.search(r"^replayed\s+(\d+) records, ([\d.]+) s of traffic in ([\d.]+) s \((\d+) records/s\)", text, re.M)
    if m:
        r["records"] = int(m.group(1))
        r["traffic_s"] = float(m.group(2))
        r["wall_s"] = float(m.group(3))
        r["records_per_s"] = int(m.group(4))
        r["ns_per_record"] = 1e9 / r["records_per_s"] if r["records_per_s"] else None
    h = parse_hists(text)
    if h:
        r["latency"] = h
        lag = h.get("release lag")
        if lag:
            r["stalled"] = lag["p99"] > STALL_NS
    m = re.search(r"^output hash (\S+)", text, re.M)
    if m:
        r["hash"] = m.group(1)
    return r


def parse_core(log: str) -> dict:
    core: dict = {"replay": {}, "pipeline": {}, "shm": [], "overload": {}, "saturation": []}
    for head, body in sections(log):
        m = re.match(r"replay(?: (\d+) aircraft)?, max speed \((\S+)\)", head)
        if m:
            core["replay"][(m.group(1) or "base", m.group(2))] = parse_replay(body)
            continue
        m = re.match(r"pipeline latency(?: (\d+) aircraft)? at (\d+)x real time \((\S+?)(, unpinned)?\)", head)
        if m:
            key = (m.group(1) or "base", m.group(3) + (" unpinned" if m.group(4) else ""))
            r = parse_replay(body)
            r["speed"] = int(m.group(2))
            core["pipeline"][key] = r
            continue
        m = re.match(r"synthetic traffic: (\d+) aircraft, (\d+) s", head)
        if m:
            core.setdefault("aircraft", []).append(int(m.group(1)))
            continue
        if head == "shared-memory ring":
            for block in re.split(r"(?=^rate\s)", body, flags=re.M):
                rate = re.search(r"^rate\s+(\d+) messages/s", block, re.M)
                lat = re.search(r"write -> read: p50 (\d+)\s+p90 (\d+)\s+p99 (\d+)\s+p99\.9 (\d+)\s+p99\.99 (\d+)\s+max (\d+)", block)
                laps = re.search(r"^read\s+(\d+) of (\d+), (\d+) laps", block, re.M)
                if rate and lat:
                    e = {"rate": int(rate.group(1))}
                    e.update(zip(("p50", "p90", "p99", "p999", "p9999", "max"), map(int, lat.groups())))
                    if laps:
                        e["read"], e["total"], e["laps"] = map(int, laps.groups())
                    core["shm"].append(e)
            continue
        if head == "overload suite":
            core["overload"] = {"pass": len(re.findall(r"^PASS", body, re.M)),
                                "fail": re.findall(r"^FAIL\s+(.*?)(?:\s+\[|$)", body, re.M)}
            continue
        m = re.match(r"saturation: (\d+) frames/s for (\d+) s", head)
        if m:
            e: dict = {"rate": int(m.group(1)), "seconds": int(m.group(2))}
            d = re.search(r"^overload\s+policy \w+, (\d+) frames dropped at the input boundary \(([\d.]+)%\)", body, re.M)
            if d:
                e["dropped"] = int(d.group(1))
                e["dropped_pct"] = float(d.group(2))
            late = re.search(r"^lateness\s+p50 ([\d.]+)\s+p99 ([\d.]+)\s+max ([\d.]+) ms", body, re.M)
            if late:
                e["sender_late_max_ms"] = float(late.group(3))
            h = parse_hists(body)
            if "queue wait" in h:
                e["queue_wait"] = h["queue wait"]
            for k in h:
                if k.startswith("receive -> state"):
                    e["receive_to_state"] = h[k]
            fr = re.search(r"^stream\s.*?(\d+) frames", body, re.M)
            if fr:
                e["frames"] = int(fr.group(1))
            core["saturation"].append(e)
    return core


TX_RE = re.compile(
    r"^(?P<name>\S+(?: > \S+)?)\s+send\(\) p50 (?P<s50>\d+) p99 (?P<s99>\d+) p99\.9 (?P<s999>\d+) max (?P<smax>\d+) ns \| "
    r"send->recv p50 (?P<e50>\d+) p99 (?P<e99>\d+) p99\.9 (?P<e999>\d+) ns \| "
    r"cores busy: sender (?P<csend>[\d.]+), process (?P<cproc>[\d.]+) \| lost (?P<lost>\d+), reordered (?P<reord>\d+)")


def parse_tx(log: str) -> list[dict]:
    """adsb-tx-bench result lines, with the '## ' section they appeared under and their report line."""
    rows = []
    for head, body in sections(log):
        sent_rate = re.search(r"^rate\s+(\d+) datagrams/s of (\d+) bytes, ([\d.]+) s x (\d+) round", body, re.M)
        last = None
        for line in body.splitlines():
            m = TX_RE.match(line.strip())
            if m:
                g = m.groupdict()
                last = {"section": head, "transport": g.pop("name")}
                last.update({k: (float(v) if "." in v else int(v)) for k, v in g.items()})
                if sent_rate:
                    last["rate"] = int(sent_rate.group(1))
                    last["size"] = int(sent_rate.group(2))
                    last["seconds"] = float(sent_rate.group(3)) * int(sent_rate.group(4))
                rows.append(last)
            elif last is not None and line.startswith("                       ") and line.strip():
                last.setdefault("report", []).append(line.strip())
    return rows


def parse_demod(log: str) -> dict:
    rounds = []
    info: dict = {}
    for head, body in sections(log):
        if head.startswith("cpu:"):
            info["cpu"] = head[4:].strip()
        elif head.startswith("simd:"):
            info["avx2"] = "avx2 yes" in head
            info["avx512f"] = "avx512f yes" in head
        elif head.startswith("max MHz:"):
            v = head.split(":", 1)[1].strip()
            info["max_mhz"] = float(v) if re.fullmatch(r"[\d.]+", v) else None
        elif head.startswith("demod round"):
            r: dict = {}
            m = re.search(r"throughput: ([\d.]+) ns/sample", body)
            if m:
                r["ns_per_sample"] = float(m.group(1))
            m = re.search(r"adsb-demod: (\d+) samples .*?, (\d+) frames", body)
            if m:
                r["samples"], r["frames"] = int(m.group(1)), int(m.group(2))
            for ev in ("cycles", "instructions", "task-clock"):
                m = re.search(rf"^perf {ev} ([\d.]+)", body, re.M)
                if m:
                    r[ev] = float(m.group(1))
            if r.get("cycles") and r.get("task-clock"):
                r["ghz"] = r["cycles"] / (r["task-clock"] * 1e6)  # task-clock is in ms
            if r:
                rounds.append(r)
    info["rounds"] = rounds
    ns = [r["ns_per_sample"] for r in rounds if "ns_per_sample" in r]
    if ns:
        info["ns_per_sample_median"] = statistics.median(ns)
        info["ns_per_sample_min"] = min(ns)
        info["ns_per_sample_max"] = max(ns)
        ghz = [r["ghz"] for r in rounds if "ghz" in r]
        if ghz:
            info["ghz_median"] = statistics.median(ghz)
            info["cycles_per_sample"] = info["ns_per_sample_median"] * info["ghz_median"]
            info["cycles_source"] = "perf (cycles / task-clock of each round)"
        elif info.get("max_mhz"):
            info["cycles_per_sample"] = info["ns_per_sample_median"] * info["max_mhz"] / 1e3
            info["cycles_source"] = "estimate: ns/sample x CPU max MHz (perf could not count)"
    return info


def parse_test(log: str) -> dict:
    t: dict = {}
    m = re.search(r"(\d+)% tests passed, (\d+) tests failed out of (\d+)", log) or \
        re.search(r"(\d+)% tests passed out of (\d+)", log)
    if m:
        if len(m.groups()) == 3:
            t["failed"], t["total"] = int(m.group(2)), int(m.group(3))
        else:
            t["failed"], t["total"] = 0, int(m.group(2))
    t["determinism"] = bool(re.search(r"^OK: all \d+ replays produced identical output", log, re.M))
    t["generated_up_to_date"] = "generated files are up to date" in log
    return t


def parse_summary(md: str) -> dict:
    s: dict = {"steps": {}}
    m = re.search(r"commit: `([0-9a-f]+)`( \(with local changes\))?", md)
    if m:
        s["commit"] = m.group(1)
        s["local_changes"] = bool(m.group(2))
    m = re.search(r"quick: (\d)", md)
    s["quick"] = bool(m and m.group(1) == "1")
    m = re.search(r"pinning: ([^;]+); tuning: ([^;\n]+)", md)
    if m:
        s["pinning"], s["tuning"] = m.group(1).strip(), m.group(2).strip()
    head = md.split("\n## Key lines", 1)[0]  # the step table; the key lines below hold other tables
    for step, result in re.findall(r"^\| (\w+) \| ([^|]+) \|", head, re.M):
        if step not in ("step",):
            s["steps"][step] = result.strip()
    return s


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def us(ns) -> str:
    if ns is None:
        return "–"
    if ns >= 1_000_000:
        return f"{ns / 1e6:,.2f} ms"
    if ns >= 10_000:
        return f"{ns / 1e3:,.0f} µs"
    if ns >= 1_000:
        return f"{ns / 1e3:,.1f} µs"
    return f"{ns:,.0f} ns"


def table(head: list[str], rows: list[list]) -> str:
    out = ["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


class Report:
    def __init__(self, files: dict[str, str]):
        self.files = files
        self.out: list[str] = []
        self.filled: dict[str, str] = {}
        self.data: dict = {}

    def h(self, title: str):
        self.out.append(f"\n## {title}\n")

    def p(self, text: str = ""):
        self.out.append(text)

    def fill(self, todo: str, how: str):
        self.filled[todo] = how

    # -- run and host --------------------------------------------------------
    def run_info(self):
        s = parse_summary(self.files.get("SUMMARY.md", ""))
        self.data["summary"] = s
        self.h("Run")
        self.p(f"- commit `{s.get('commit', '?')}`{' (with local changes: not a clean commit)' if s.get('local_changes') else ''}")
        self.p(f"- pinning {s.get('pinning', '?')}, tuning {s.get('tuning', '?')}")
        if s.get("quick"):
            self.p("- **--quick run: a smoke test of the suite, not numbers for the report**")
        if s["steps"]:
            self.p()
            self.p(table(["step", "result"], [[k, v] for k, v in s["steps"].items()]))
        cfg = self.files.get("configure-release.txt", "")
        feats = re.findall(r"adsb: (io_uring transport|AF_XDP transport|librtlsdr IQ source) (\d)", cfg)
        if feats:
            self.data["features"] = {k: v == "1" for k, v in feats}
            self.p()
            self.p("Built with: " + ", ".join(f"{k} {'yes' if v == '1' else '**no**'}" for k, v in feats))
        t = self.files.get("test.log")
        if t:
            tr = parse_test(t)
            self.data["test"] = tr
            ok = tr.get("failed") == 0 and tr["determinism"] and tr["generated_up_to_date"]
            self.p()
            self.p(f"Tests: {tr.get('total', '?')} run, {tr.get('failed', '?')} failed; determinism check "
                   f"{'OK' if tr['determinism'] else 'NOT OK'}; generated protocol files "
                   f"{'up to date' if tr['generated_up_to_date'] else 'NOT checked/up to date'}."
                   f"{'' if ok else ' **The numbers below are only worth something once these pass.**'}")

    def host(self):
        raw = self.files.get("host.json")
        if not raw:
            return
        try:
            checks = json.loads(raw).get("checks", {})
        except json.JSONDecodeError:
            self.p("\nhost.json does not parse")
            return
        self.data["host"] = checks
        self.h("7.1 The host (`host.json`)")
        keep = ["os", "arch", "kernel", "cpu_model", "cpu_count", "logical_cpus", "smt", "cache_line", "governor",
                "turbo", "isolcpus", "nohz_full", "rcu_nocbs", "hugepages_2m", "resctrl", "io_uring", "af_xdp",
                "nic_timestamping", "tool_perf"]
        rows = [[k, checks[k].get("status", ""), checks[k].get("value", "")] for k in keep if k in checks]
        rows += [[k, v.get("status", ""), v.get("value", "")] for k, v in checks.items() if k not in keep
                 and not k.startswith("tool_")]
        self.p(table(["check", "status", "value"], rows))
        log = self.files.get("host.log", "")
        m = re.search(r"^Model name:\s*(.+)$", log, re.M)
        if m:
            self.p(f"\nlscpu model: {m.group(1).strip()}")
        self.fill("7.1 Describe the host", "host.json table above")

    # -- core ----------------------------------------------------------------
    def core(self):
        log = self.files.get("core.log")
        if not log:
            return
        c = parse_core(log)
        self.data["core"] = {k: ({f"{a}/{b}": v for (a, b), v in val.items()} if isinstance(val, dict) and
                                 val and isinstance(next(iter(val)), tuple) else val) for k, val in c.items()}
        big = max(c.get("aircraft", [0]) or [0])
        base_n = min(c.get("aircraft", [0]) or [0])

        def tail_ok(r):
            return "" if not r.get("stalled") else " (stall)"

        # Pipeline latency (and stall check)
        self.h("Pipeline latency, decode + state (core step; §7.3 ablation, §7.5)")
        rows = []
        for (n, build), r in c["pipeline"].items():
            lat = r.get("latency", {})
            lag = lat.get("release lag", {})
            ds = lat.get("decode+state", {})
            tot = lat.get("total", {})
            rows.append([base_n if n == "base" else n, build, f"{r.get('speed')}x", f"{r.get('records_per_s', 0):,}",
                         us(ds.get("p50")), us(ds.get("p99")), us(tot.get("p50")), us(tot.get("p99")),
                         us(tot.get("p999")), us(tot.get("max")), us(lag.get("p99")),
                         "**unreliable tails (host stall)**" if r.get("stalled") else "ok"])
        if rows:
            self.p(table(["aircraft", "build", "speed", "records/s", "decode+state p50", "p99", "total p50", "p99",
                          "p99.9", "max", "release lag p99", "tails"], rows))
            self.p(f"\nA release lag p99 above {us(STALL_NS)} means the host held the replay threads up: "
                   "medians stand, tails of that run do not (pin with --cpus, tune with --tune, rerun).")

        # §7.3 ablation table
        def pl(n, b):
            return c["pipeline"].get((n, b), {})

        def rp(n, b):
            return c["replay"].get((n, b), {})

        full = pl("base", "bench")
        if full:
            self.h("7.3 PGO and ablation (rows this run fills)")
            fr = rp("base", "bench").get("records_per_s")
            rows = []
            for label, pr, rr in (("Full build", full, rp("base", "bench")),
                                  ("Naive queues and table (ADSB_NAIVE)", pl("base", "naive-baseline"),
                                   rp("base", "naive-baseline")),
                                  ("Unpinned threads", pl("base", "bench unpinned"), {})):
                if not pr and not rr:
                    continue
                ds = pr.get("latency", {}).get("decode+state", {})
                thr = rr.get("records_per_s")
                delta = f"{(thr / fr - 1) * 100:+.1f}% throughput" if thr and fr and label != "Full build" else ""
                if label == "Unpinned threads" and ds and full.get("latency", {}).get("decode+state"):
                    f50 = full["latency"]["decode+state"]["p50"]
                    delta = f"{(ds['p50'] / f50 - 1) * 100:+.1f}% decode+state p50" if f50 else ""
                rows.append([label, f"{us(ds.get('p50'))} / {us(ds.get('p99'))}{tail_ok(pr)}",
                             f"{thr:,}" if thr else "–", "–", delta])
            self.p(table(["Configuration", "Decode + state per frame (p50 / p99)", "Replay throughput (frames/s)",
                          "Cycles/frame", "Δ vs full build"], rows))
            self.p("\nThe naive build swaps both the queues (mutex) and the table (`unordered_map`) at once; "
                   "separate rows and PGO need builds this suite does not make. Cycles/frame: not measured.")
            self.fill("7.3 PGO and ablation", "full / naive / unpinned rows (PGO and single-swap rows: not measured)")

        # §6.5 + §7.5 at 10,000 aircraft
        bb, bn = rp(str(big), "bench"), rp(str(big), "naive-baseline")
        if bb:
            self.h(f"6.5 Same at {big:,} aircraft (full engine per frame, replay at max speed)")
            rows = [["flat (bench build)", f"{bb['ns_per_record']:.0f} ns" if bb.get("ns_per_record") else "–",
                     f"{bb.get('records_per_s', 0):,}"]]
            if bn:
                rows.append(["naive", f"{bn['ns_per_record']:.0f} ns" if bn.get("ns_per_record") else "–",
                             f"{bn.get('records_per_s', 0):,}"])
            self.p(table(["engine", "per frame (wall / records)", "records/s"], rows))
            self.p("\nPer frame here = replay wall time / records (decode + state + replay loop), not the "
                   "microbenchmark's BM_EngineOnFrame (300 aircraft) shown under microbenchmarks.")
            self.fill("6.5 Same at 10,000 aircraft", f"replay of {big:,} aircraft")
            p = pl(str(big), "bench")
            self.h(f"7.5 {big:,}-aircraft load (rows this run fills)")
            lat = p.get("latency", {}).get("total", {})
            self.p(table(["Stage", "Frames/s", "p50", "p99", "p99.9", "CPU", "Drops"],
                         [["Replay, decode + state", f"{bb.get('records_per_s', 0):,} (max speed); "
                           f"{p.get('records_per_s', 0):,} paced at {p.get('speed', '?')}x",
                           us(lat.get("p50")), us(lat.get("p99")) + tail_ok(p), us(lat.get("p999")) + tail_ok(p),
                           "1 core (+1 reader)", "0 (lossless replay)"]]))
            self.p("\n`adsb-live` → feed and feed → gateway → WebSocket at this load: the legacy step with "
                   "`--legacy-scenarios \"... 10000\"` (below, if run). Browser render: not measured.")
            self.fill("7.5 10,000-aircraft load", "replay row (live/gateway rows from the legacy step if run with 10000)")

        # Saturation
        if c["saturation"]:
            self.h("6.7 Saturation points on the host (adsb-live --publish, real work)")
            rows = []
            point = None
            for e in c["saturation"]:
                qw = e.get("queue_wait", {})
                if e.get("dropped_pct", 100) < 0.1:
                    point = e["rate"]
                rows.append([f"{e['rate']:,}", f"{e['frames']:,}" if "frames" in e else "–",
                             f"{e['dropped_pct']:.2f}%" if "dropped_pct" in e else "–",
                             us(qw.get("p50")), us(qw.get("p99")), us(qw.get("max")),
                             f"{e['sender_late_max_ms']:.1f} ms" if "sender_late_max_ms" in e else "–"])
            self.p(table(["offered frames/s", "frames received", "dropped at input", "queue wait p50", "p99", "max",
                          "sender max lateness"], rows))
            self.p(f"\nHighest offered rate with < 0.1% dropped: {f'{point:,} frames/s' if point else 'none of the rates'}. "
                   "Loss above it is counted at the input boundary (policy drop).")
            self.fill("6.7 Saturation points on the host", "saturation sweep")
        if c["overload"]:
            o = c["overload"]
            self.p(f"\nOverload suite (check-overload.sh, simulated 10 µs/frame work): {o['pass']} passed, "
                   f"{len(o['fail'])} failed{': ' + '; '.join(o['fail']) if o['fail'] else ''}.")

        # Shared-memory ring
        if c["shm"]:
            self.h("7.4 Shared-memory ring (same host; core step)")
            self.p(table(["rate msg/s", "write → read p50", "p99", "p99.9", "p99.99", "max", "laps"],
                         [[f"{e['rate']:,}", us(e["p50"]), us(e["p99"]), us(e["p999"]), us(e["p9999"]),
                           us(e["max"]), e.get("laps", "–")] for e in c["shm"]]))

    def microbench(self):
        raw = self.files.get("microbench.json")
        if not raw:
            return
        try:
            mb = json.loads(raw)
        except json.JSONDecodeError:
            self.p("\nmicrobench.json does not parse (the step may have been interrupted)")
            return
        ctx = mb.get("context", {})
        self.h("Microbenchmarks (`microbench.json`)")
        self.p(f"CPU {ctx.get('num_cpus', '?')} × {ctx.get('mhz_per_cpu', '?')} MHz, scaling "
               f"{'on' if ctx.get('cpu_scaling_enabled') else 'off'}, build {ctx.get('library_build_type', '?')}")
        rows = []
        for b in mb.get("benchmarks", []):
            if b.get("run_type") == "aggregate":
                continue
            extra = []
            if "items_per_second" in b:
                extra.append(f"{1e9 / b['items_per_second']:.2f} ns/item" if b["items_per_second"] else "")
            if "ns_per_frame" in b:  # an inverted rate counter: seconds per frame
                extra.append(f"{b['ns_per_frame'] * 1e9:.1f} ns/frame")
            if b.get("label"):
                extra.append(b["label"])
            rows.append([b.get("name"), f"{b.get('real_time', 0):.3g} {b.get('time_unit', '')}", ", ".join(e for e in extra if e)])
        self.p(table(["benchmark", "time", "per item"], rows))

    def demod(self):
        log = self.files.get("demod.log")
        if not log:
            return
        d = parse_demod(log)
        self.data["demod"] = d
        if not d.get("rounds"):
            return
        self.h("6.1 Demodulator speed in cycles/sample (demod step)")
        self.p(f"CPU {d.get('cpu') or '?'}; AVX2 {'yes' if d.get('avx2') else 'no'}, AVX-512F "
               f"{'yes' if d.get('avx512f') else 'no'}")
        rows = [[i + 1, r.get("ns_per_sample", "–"), f"{r['ghz']:.2f}" if "ghz" in r else "–",
                 f"{r['ns_per_sample'] * r['ghz']:.1f}" if "ghz" in r and "ns_per_sample" in r else "–",
                 r.get("frames", "–")] for i, r in enumerate(d["rounds"])]
        self.p(table(["round", "ns/sample", "GHz (perf)", "cycles/sample", "frames"], rows))
        if "ns_per_sample_median" in d:
            cps = d.get("cycles_per_sample")
            self.p(f"\nMedian {d['ns_per_sample_median']:.2f} ns/sample (range {d['ns_per_sample_min']:.2f}–"
                   f"{d['ns_per_sample_max']:.2f}), {1e9 / d['ns_per_sample_median'] / 2.4e6:.0f}× real time at 2.4 MS/s; "
                   + (f"**{cps:.1f} cycles/sample** ({d['cycles_source']}); target 10." if cps else
                      "cycles/sample unknown (no perf and no CPU max MHz)."))
            self.fill("6.1 Speed in cycles/sample on AVX2", "demod step"
                      + ("" if d.get("avx2") else " (this host has no AVX2: say so)"))

    # -- transports ----------------------------------------------------------
    def transports(self):
        rows_all = []
        for f in ("transports.log", "xdp.log"):
            if f in self.files:
                rows_all += [dict(r, log=f) for r in parse_tx(self.files[f])]
        if not rows_all:
            return
        self.data["transports"] = rows_all
        self.h("7.4 Transports on one histogram (transports and xdp steps)")
        rows = []
        for r in rows_all:
            where = r["log"].split(".")[0] + (f": {r['section']}" if r["section"] else "")
            rows.append([where, r["transport"], f"{us(r['s50'])} / {us(r['s99'])}",
                         f"{us(r['e50'])} / {us(r['e99'])} / {us(r['e999'])}",
                         f"{r['lost']}" + (f" of {int(r['rate'] * r['seconds']):,}" if "rate" in r else ""),
                         f"{r['csend']:.2f} + {r['cproc']:.2f}"])
        self.p(table(["run", "transport > receiver", "`send()` p50 / p99", "send → recv p50 / p99 / p99.9", "Loss",
                      "Cores busy (sender + process)"], rows))
        reports = [(r["transport"], line) for r in rows_all for line in r.get("report", [])]
        if reports:
            self.p("\nWhat the kernel granted (AF_XDP mode, attach mode, io_uring):")
            for t, line in reports:
                self.p(f"- {t}: {line}")
        self.fill("7.4 All transports, same histograms", "transports" + (" + xdp" if "xdp.log" in self.files else ""))
        zc = [r for r in rows_all if r["log"] == "xdp.log" and "zero-copy" in r["section"]
              and any("zerocopy" in line for line in r.get("report", []))]
        if zc:
            self.fill("6.6 AF_XDP zero-copy", "xdp step, zero-copy section")
        elif "xdp.log" in self.files and "zero-copy: not available" in self.files["xdp.log"]:
            self.fill("6.6 AF_XDP zero-copy", "xdp step: zero-copy NOT available on this NIC (state that)")

    # -- IQ, carrier, legacy -------------------------------------------------
    def iqlatency(self):
        md = self.files.get("iqlatency/summary.md")
        if not md:
            return
        self.h("6.1 IQ sample → feed datagram on the host (iqlatency step)")
        self.p(md.strip())
        raw = self.files.get("iqlatency/summary.json")
        if raw:
            try:
                s = json.loads(raw)
                unp = s.get("unpaced", {})
                nsps = unp.get("ns_per_sample")
                self.p(f"\nUnpaced demodulation {f'{nsps:.2f}' if isinstance(nsps, (int, float)) else '?'} ns/sample; "
                       f"{s.get('rounds')} rounds × {s.get('seconds')} s; stall threshold {s.get('stall_ms')} ms.")
            except json.JSONDecodeError:
                pass

    def carrier(self):
        raw = self.files.get("carrier/study.json")
        if not raw:
            return
        try:
            s = json.loads(raw)
        except json.JSONDecodeError:
            return
        m = s.get("metrics", s)
        keys = ["messages", "messages_used", "aircraft", "rx_ppm", "rx_ppm_se", "rx_group_aircraft",
                "rx_aircraft_above_group", "rx_lo_drift_ppm_per_s", "offset_abs_p50_hz", "offset_abs_max_hz",
                "drift_abs_p50_hz_per_s", "residual_sd_p50_hz", "incoherent_aircraft"]
        self.h("Carrier study (carrier step; REPORT 6.2 'TODO (real recordings)')")
        self.p(table(["metric", "value"], [[k, f"{m[k]:.4g}" if isinstance(m[k], float) else m[k]]
                                           for k in keys if k in m]))
        log = self.files.get("carrier.log", "")
        cl = re.search(r"frames with clipped samples: .*", log)
        if cl:
            self.p(f"\n{cl.group(0)}")

    def legacy(self):
        md = self.files.get("legacy/report.md")
        if not md:
            return
        self.h("6.8 / §4 Final before/after table (legacy step)")
        stall = re.search(r"^> \*\*Host stalls detected.*$", md, re.M)
        self.p(stall.group(0) if stall else "No host stall flagged by bench/legacy/analyze.py.")
        for title in ("Before vs. after", "Inside the new pipeline"):
            m = re.search(rf"^#+ {re.escape(title)}.*?\n(.*?)(?=^#+ |\Z)", md, re.M | re.S)
            if m:
                tbl = "\n".join(line for line in m.group(1).splitlines() if line.startswith("|"))
                self.p(f"\n**{title}**\n\n{tbl}")
        env = re.search(r"^Environment: .*$", md, re.M)
        if env:
            self.p(f"\n{env.group(0)}")
        self.fill("§4 / 6.8 Final before/after table", "legacy/report.md")
        if re.search(r"^\| 10,000 \|", md, re.M):
            self.fill("7.5 10,000-aircraft load (live + gateway rows)", "legacy scenario 10000")

    def coverage(self):
        todos = [
            ("§3 G: final numbers", "§4 / 6.8 Final before/after table"),
            ("§3 E: AF_XDP zero-copy", "6.6 AF_XDP zero-copy"),
            ("§4 rerun bench/legacy", "§4 / 6.8 Final before/after table"),
            ("6.1 Speed in cycles/sample on AVX2", "6.1 Speed in cycles/sample on AVX2"),
            ("6.5 Same at 10,000 aircraft", "6.5 Same at 10,000 aircraft"),
            ("6.6 All transports, same histograms, pinned cores", "7.4 All transports, same histograms"),
            ("6.6 AF_XDP zero-copy", "6.6 AF_XDP zero-copy"),
            ("6.7 Saturation points on the host", "6.7 Saturation points on the host"),
            ("6.8 Final before/after table", "§4 / 6.8 Final before/after table"),
            ("6.12 Render to pixels, frame rate", None),
            ("7.1 Describe the host", "7.1 Describe the host"),
            ("7.2 Tail analysis (perf, ftrace, bpftrace)", None),
            ("7.3 PGO and ablation", "7.3 PGO and ablation"),
            ("7.4 Transports on one histogram", "7.4 All transports, same histograms"),
            ("7.5 10,000-aircraft load", "7.5 10,000-aircraft load"),
            ("7.6 Noisy-neighbor isolation matrix", None),
        ]
        self.h("REPORT.md `TODO (benchmark host)` coverage")
        rows = []
        for todo, key in todos:
            if key is None:
                rows.append([todo, "no step measures this"])
            elif key in self.filled:
                rows.append([todo, f"filled: {self.filled[key]}"])
            else:
                rows.append([todo, "not in this run"])
        self.p(table(["TODO", "this run"], rows))
        self.data["coverage"] = {t: r for t, r in rows}

    def build(self) -> str:
        self.run_info()
        self.host()
        self.core()
        self.demod()
        self.transports()
        self.iqlatency()
        self.legacy()
        self.carrier()
        self.microbench()
        self.coverage()
        return "\n".join(self.out).lstrip() + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run", help="RUN.tar.gz from bench/lab/run.sh, or its results directory")
    ap.add_argument("--json", action="store_true", help="print the parsed numbers as JSON instead")
    a = ap.parse_args(argv)
    if not os.path.exists(a.run):
        print(f"analyze.py: no such file or directory: {a.run}", file=sys.stderr)
        return 2
    try:
        files = load_run(a.run)
    except (tarfile.TarError, OSError) as e:
        print(f"analyze.py: cannot read {a.run}: {e}", file=sys.stderr)
        return 2
    if "SUMMARY.md" not in files:
        print(f"analyze.py: {a.run} has no SUMMARY.md: not a bench/lab/run.sh result", file=sys.stderr)
        return 2
    rep = Report(files)
    text = rep.build()
    if a.json:
        print(json.dumps(rep.data, indent=2, default=str))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

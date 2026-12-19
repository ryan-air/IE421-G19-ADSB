#!/usr/bin/env python3
"""Tests for bench/lab/analyze.py, on fixture logs in the tools' own output
formats (Linux-only outputs: io_uring, AF_XDP, perf, legacy report).

    python3 -m unittest discover -s bench/lab -p 'test_*.py' -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import sys
import tarfile
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import analyze  # noqa: E402

LEGACY_REPORT = HERE.parent / "results" / "legacy-baseline" / "report.md"

SUMMARY = """# Benchmark run 20261220T120000Z

- commit: `0123456789abcdef0123456789abcdef01234567`
- steps: host build test core demod transports xdp legacy
- compiler: g++-14 (g++-14 (Ubuntu 14.2.0) 14.2.0)
- pinning: 2,3; tuning: 2-5; quick: 0

| step | result | log |
|---|---|---|
| host | ok (3 s) | host.log |
| build | ok (412 s) | build.log |
| test | ok (95 s) | test.log |
| core | ok (601 s) | core.log |
| demod | ok (70 s) | demod.log |
| transports | ok (60 s) | transports.log |
| xdp | ok (120 s) | xdp.log |
| legacy | ok (1500 s) | legacy.log |

## Key lines

### core
```
| Block | Last sample -> packet sent | p99 |
```
"""

CONFIGURE = """-- adsb: io_uring transport 1 (ADSB_IO_URING=AUTO)
-- adsb: AF_XDP transport 1 (ADSB_AF_XDP=AUTO)
-- adsb: librtlsdr IQ source 0 (ADSB_RTLSDR=AUTO)
"""

TEST_LOG = """100% tests passed, 0 tests failed out of 578
OK: all 7 replays produced identical output
generated files are up to date
"""


def hist(name, p50, p99, p999, p9999, mx):
    return f"  {name:<14} p50 {p50:8d}  p99 {p99:8d}  p99.9 {p999:8d}  p99.99 {p9999:8d}  max {mx:10d} ns"


def replay(records, wall, pipeline=None):
    out = [f"recording   /x/traffic.adsbrec (synth, {records} records)",
           f"replayed    {records} records, 120.0 s of traffic in {wall:.3f} s ({int(records / wall)} records/s)",
           "output hash abc123"]
    if pipeline:
        out.append("latency (per record):")
        out += [hist(n, *v) for n, v in pipeline.items()]
    return "\n".join(out)


CALM = {"release lag": (30, 900, 2000, 5000, 9000), "queue": (100, 400, 900, 2000, 5000),
        "decode+state": (120, 600, 1500, 3000, 9000), "total": (300, 1200, 3000, 6000, 20000)}
STALLED = dict(CALM, **{"release lag": (40, 2_500_000, 9_000_000, 9_500_000, 12_000_000)})

CORE_LOG = "\n".join([
    "## microbenchmarks",
    "## synthetic traffic: 3000 aircraft, 120 s",
    "## replay, max speed (bench)", replay(1_440_000, 0.72),
    "## pipeline latency at 20x real time (bench)", replay(1_440_000, 6.0, CALM),
    "## replay, max speed (naive-baseline)", replay(1_440_000, 0.80),
    "## pipeline latency at 20x real time (naive-baseline)", replay(1_440_000, 6.0, CALM),
    "## pipeline latency at 20x real time (bench, unpinned)", replay(1_440_000, 6.0, STALLED),
    "## synthetic traffic: 10000 aircraft, 60 s",
    "## replay 10000 aircraft, max speed (bench)", replay(2_400_000, 1.5),
    "## replay 10000 aircraft, max speed (naive-baseline)", replay(2_400_000, 2.0),
    "## pipeline latency 10000 aircraft at 5x real time (bench)", replay(2_400_000, 12.0, CALM),
    "## overload suite",
    "PASS  half: adsb-live and its subscriber exited cleanly",
    "FAIL  x10: queue wait bounded (121 ms max, bound 100 ms)   [(( 121 <= 100 ))]",
    "## saturation: 1000000 frames/s for 6 s",
    "lateness    p50 0.003  p99 0.009  max 3.838 ms (behind schedule = consumer pushed back)",
    "stream      42066208 bytes, 5998865 frames, 0 truncated, 0 bad type, 0 bytes skipped",
    "engine      5998865 frames, 4638 bad, 118582 duplicates, A/P accepted 214089 / rejected 836",
    "overload    policy drop, 0 frames dropped at the input boundary (0.0000%), queue high water 4073 of 65536",
    "  queue wait             p50     1791  p99   807935  p99.9  1355775  max    2758166 ns  (n=1998865)",
    "  receive -> state done  p50     2503  p99   910335  p99.9  1476607  max    2763875 ns  (n=1998865)",
    "## saturation: 2000000 frames/s for 6 s",
    "lateness    p50 0.003  p99 0.010  max 4.000 ms (behind schedule = consumer pushed back)",
    "stream      84066208 bytes, 11997730 frames, 0 truncated, 0 bad type, 0 bytes skipped",
    "overload    policy drop, 527900 frames dropped at the input boundary (4.4000%), queue high water 65536 of 65536",
    "  queue wait             p50     9000  p99  2000000  p99.9  3000000  max    4000000 ns  (n=11469830)",
    "## shared-memory ring",
    "rate        100000 messages/s for 10.0 s, 65536-slot ring, cpus 2,3",
    "read        1000000 of 1000000, 0 laps, writer max lateness 12.5 us",
    "latency     write -> read: p50 125  p90 150  p99 209  p99.9 400  p99.99 900  max 5000 ns",
])


def tx_line(name, s, e, cs, cp, lost):
    return (f"{name:<22} send() p50 {s[0]} p99 {s[1]} p99.9 {s[2]} max {s[3]} ns | send->recv p50 {e[0]} p99 {e[1]} "
            f"p99.9 {e[2]} ns | cores busy: sender {cs:.2f}, process {cp:.2f} | lost {lost}, reordered 0, "
            f"sender max late 12.0 us")


RATE = "rate        100000 datagrams/s of 1200 bytes, 3.0 s x 5 round(s) per transport, cpus 2,3, sq cpu -1, to 127.0.0.1"
PAD = "                       "
TRANSPORTS_LOG = "\n".join([
    RATE,
    tx_line("kernel > kernel", (1459, 3000, 9000, 50000), (1700, 4000, 12000), 0.31, 0.62, 0),
    tx_line("uring > kernel", (208, 500, 2000, 30000), (1500, 3500, 11000), 1.01, 1.30, 0),
    PAD + "io_uring    uring: 1500000 queued, 1500000 completed, 0 failed (last errno 0), 0 reordered",
    tx_line("uring-nosqpoll > kernel", (1625, 3200, 9500, 60000), (1600, 3600, 11500), 0.35, 0.66, 3),
])
XDP_LOG = "\n".join([
    "+ ping -c 3 10.77.0.2",
    "## AF_XDP copy mode, both ends (kernel transports in the same rounds as the control)",
    RATE.replace("127.0.0.1", "10.77.0.2 in netns adsblab"),
    tx_line("kernel > xdp", (750, 1500, 4000, 20000), (1130, 2500, 8000), 0.30, 0.60, 0),
    PAD + "af_xdp rx copy/driver: 1500000 received, 0 rejected, kernel drops 0 (ring full 0)",
    tx_line("xdp > xdp", (750, 1500, 4000, 20000), (1000, 2400, 7000), 0.30, 0.60, 0),
    PAD + "af_xdp      enp1s0f0, copy mode: 1500000 queued, 1500000 completed, 0 invalid, 10 kicks (0 retried, "
    "0 failed, last errno 0), 0 frame waits; af_xdp rx copy/driver: 1500000 received, 0 rejected, kernel drops 0 "
    "(ring full 0)",
    "## AF_XDP zero-copy mode, both ends",
    RATE.replace("127.0.0.1", "10.77.0.2 in netns adsblab"),
    tx_line("xdp > xdp", (300, 700, 2000, 15000), (600, 1400, 5000), 0.30, 0.60, 0),
    PAD + "af_xdp      enp1s0f0, zerocopy mode: 1500000 queued, 1500000 completed, 0 invalid, 10 kicks (0 retried, "
    "0 failed, last errno 0), 0 frame waits; af_xdp rx zerocopy/driver: 1500000 received, 0 rejected, kernel drops 0 "
    "(ring full 0)",
    "## ten times the rate, zerocopy mode",
    RATE.replace("100000", "1000000"),
    tx_line("xdp > xdp", (310, 720, 2100, 16000), (650, 1500, 5200), 0.90, 1.20, 12),
])


def demod_round(ns, cycles=None, ms=None):
    out = [f"adsb-demod: 96000000 samples (40.00 s at 2.400 MS/s, cu8), 25035 frames, 812 of them by the sequence detector",
           f"  throughput: {ns:.2f} ns/sample (166.7 MS/s, 69.4x real time; magnitude exact, one thread)"]
    if cycles is not None:
        out += [f"perf cycles {cycles}", "perf instructions 1200000000", f"perf task-clock {ms}"]
    return "\n".join(out)


# 3.0 GHz: cycles / (task-clock ms * 1e6) = 3.0
DEMOD_LOG = "\n".join([
    "## cpu: Intel(R) Xeon(R) Gold 6338 CPU @ 2.00GHz",
    "## simd: avx2 yes, avx512f yes (the demodulator uses four-wide SSE2/NEON vectors; ...)",
    "## max MHz: 3200.0000",
    "## demod round 1", demod_round(4.00, 1_500_000_000, 500.0),
    "## demod round 2", demod_round(4.20, 1_500_000_000, 500.0),
    "## demod round 3", demod_round(3.90, 1_500_000_000, 500.0),
])
DEMOD_LOG_NO_PERF = "\n".join([
    "## cpu: some cpu", "## simd: avx2 no, avx512f no", "## max MHz: 2000.0000",
    "## demod round 1", demod_round(5.0), "## demod round 2", demod_round(6.0),
])

HOST_JSON = json.dumps({"host": "lab", "checks": {
    "os": {"status": "info", "value": "Linux 6.8.0"}, "cpu_model": {"status": "info", "value": "Xeon"},
    "isolcpus": {"status": "ok", "value": "2-5"}, "tool_perf": {"status": "ok", "value": "/usr/bin/perf"}}})


def write_run(root: pathlib.Path, files: dict[str, str]) -> pathlib.Path:
    run = root / "20261220T120000Z"
    for name, text in files.items():
        p = run / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    tgz = root / "20261220T120000Z.tar.gz"
    with tarfile.open(tgz, "w:gz") as t:
        t.add(run, arcname=run.name)
    return tgz


def full_files() -> dict[str, str]:
    files = {"SUMMARY.md": SUMMARY, "test.log": TEST_LOG, "configure-release.txt": CONFIGURE, "host.json": HOST_JSON, "core.log": CORE_LOG,
             "demod.log": DEMOD_LOG, "transports.log": TRANSPORTS_LOG, "xdp.log": XDP_LOG}
    if LEGACY_REPORT.exists():
        files["legacy/report.md"] = LEGACY_REPORT.read_text()
    return files


def run_main(args) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = analyze.main(args)
    return rc, out.getvalue(), err.getvalue()


class Parsers(unittest.TestCase):
    def test_replay_and_stall(self):
        c = analyze.parse_core(CORE_LOG)
        self.assertEqual(c["replay"][("base", "bench")]["records_per_s"], 2_000_000)
        self.assertAlmostEqual(c["replay"][("10000", "naive-baseline")]["ns_per_record"], 1e9 / 1_200_000)
        self.assertFalse(c["pipeline"][("base", "bench")]["stalled"])
        self.assertTrue(c["pipeline"][("base", "bench unpinned")]["stalled"])
        self.assertEqual(c["pipeline"][("10000", "bench")]["speed"], 5)
        self.assertEqual(c["pipeline"][("base", "bench")]["latency"]["decode+state"]["p99"], 600)
        self.assertEqual(c["aircraft"], [3000, 10000])

    def test_saturation_shm_overload(self):
        c = analyze.parse_core(CORE_LOG)
        s1, s2 = c["saturation"]
        self.assertEqual((s1["rate"], s1["dropped_pct"], s1["frames"]), (1_000_000, 0.0, 5_998_865))
        self.assertEqual(s1["queue_wait"]["p99"], 807_935)
        self.assertEqual(s1["receive_to_state"]["p50"], 2503)
        self.assertAlmostEqual(s2["dropped_pct"], 4.4)
        self.assertAlmostEqual(s2["sender_late_max_ms"], 4.0)
        self.assertEqual(c["shm"][0]["p99"], 209)
        self.assertEqual(c["shm"][0]["laps"], 0)
        self.assertEqual(c["overload"]["pass"], 1)
        self.assertEqual(c["overload"]["fail"], ["x10: queue wait bounded (121 ms max, bound 100 ms)"])

    def test_transports(self):
        rows = analyze.parse_tx(TRANSPORTS_LOG)
        self.assertEqual([r["transport"] for r in rows], ["kernel > kernel", "uring > kernel", "uring-nosqpoll > kernel"])
        self.assertEqual(rows[1]["s50"], 208)
        self.assertEqual(rows[2]["lost"], 3)
        self.assertEqual(rows[1]["report"][0][:8], "io_uring")
        self.assertEqual(rows[0]["seconds"], 15.0)
        x = analyze.parse_tx(XDP_LOG)
        self.assertEqual(len(x), 4)
        self.assertTrue(x[2]["section"].startswith("AF_XDP zero-copy"))
        self.assertIn("zerocopy mode", x[2]["report"][0])
        self.assertEqual(x[3]["rate"], 1_000_000)

    def test_demod_cycles_from_perf(self):
        d = analyze.parse_demod(DEMOD_LOG)
        self.assertTrue(d["avx2"])
        self.assertAlmostEqual(d["ghz_median"], 3.0)
        self.assertAlmostEqual(d["ns_per_sample_median"], 4.0)
        self.assertAlmostEqual(d["cycles_per_sample"], 12.0)
        self.assertIn("perf", d["cycles_source"])

    def test_demod_cycles_estimate_without_perf(self):
        d = analyze.parse_demod(DEMOD_LOG_NO_PERF)
        self.assertFalse(d["avx2"])
        self.assertAlmostEqual(d["cycles_per_sample"], 5.5 * 2.0)
        self.assertIn("estimate", d["cycles_source"])

    def test_summary_ignores_key_line_tables(self):
        s = analyze.parse_summary(SUMMARY)
        self.assertNotIn("Block", s["steps"])
        self.assertEqual(s["steps"]["xdp"], "ok (120 s)")
        self.assertFalse(s["quick"])
        self.assertEqual((s["pinning"], s["tuning"]), ("2,3", "2-5"))

    def test_test_log(self):
        t = analyze.parse_test(TEST_LOG)
        self.assertEqual((t["failed"], t["total"]), (0, 578))
        self.assertTrue(t["determinism"])
        t = analyze.parse_test("97% tests passed, 3 tests failed out of 100\n")
        self.assertEqual((t["failed"], t["total"]), (3, 100))
        self.assertFalse(t["determinism"])


class EndToEnd(unittest.TestCase):
    def test_full_run_fills_every_measurable_todo(self):
        with tempfile.TemporaryDirectory() as d:
            tgz = write_run(pathlib.Path(d), full_files())
            for target in (tgz, pathlib.Path(d) / "20261220T120000Z"):
                rc, out, _ = run_main([str(target)])
                self.assertEqual(rc, 0)
                self.assertIn("12.0 cycles/sample", out)
                self.assertIn("**unreliable tails (host stall)**", out)
                self.assertIn("Highest offered rate with < 0.1% dropped: 1,000,000 frames/s", out)
                self.assertIn("6.5 Same at 10,000 aircraft", out)
                self.assertIn("| uring > kernel | 208 ns / 500 ns |", out)
                self.assertIn("zerocopy mode", out)
                self.assertIn("io_uring transport yes, AF_XDP transport yes, librtlsdr IQ source **no**", out)
                cov = out.split("`TODO (benchmark host)` coverage", 1)[1]
                for todo in ("6.1 Speed in cycles/sample", "6.5 Same at 10,000", "6.6 AF_XDP zero-copy",
                             "6.7 Saturation", "7.1 Describe the host", "7.3 PGO", "7.4 Transports", "7.5 10,000"):
                    line = next(x for x in cov.splitlines() if todo in x)
                    self.assertIn("filled", line, line)
                if LEGACY_REPORT.exists():
                    self.assertIn("filled: legacy/report.md", cov)
                    self.assertIn("Host stalls detected", out)
                for todo in ("7.2 Tail analysis", "7.6 Noisy-neighbor", "6.12 Render"):
                    self.assertIn("no step measures this", next(x for x in cov.splitlines() if todo in x))

    def test_json(self):
        with tempfile.TemporaryDirectory() as d:
            tgz = write_run(pathlib.Path(d), full_files())
            rc, out, _ = run_main([str(tgz), "--json"])
            self.assertEqual(rc, 0)
            data = json.loads(out)
            self.assertAlmostEqual(data["demod"]["cycles_per_sample"], 12.0)
            self.assertEqual(data["test"]["total"], 578)

    def test_zero_copy_unavailable_is_reported_not_filled(self):
        files = full_files()
        files["xdp.log"] = XDP_LOG.split("## AF_XDP zero-copy")[0] + (
            "## AF_XDP zero-copy mode, both ends\nadsb-tx-bench: xdp: zero-copy not supported\n"
            "zero-copy: not available on this driver/port (the copy-mode numbers above stand)\n")
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = run_main([str(write_run(pathlib.Path(d), files))])
            self.assertEqual(rc, 0)
            self.assertIn("zero-copy NOT available", out)

    def test_partial_run(self):
        files = {"SUMMARY.md": SUMMARY.replace("quick: 0", "quick: 1"), "transports.log": TRANSPORTS_LOG}
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = run_main([str(write_run(pathlib.Path(d), files))])
            self.assertEqual(rc, 0)
            self.assertIn("smoke test", out)
            self.assertIn("not in this run", out)

    def test_not_a_run(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err = run_main([d])
            self.assertEqual(rc, 2)
            self.assertIn("no SUMMARY.md", err)
            rc, _, err = run_main([os.path.join(d, "missing.tar.gz")])
            self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()

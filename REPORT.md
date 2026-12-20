# ADS-B signal recovery and aircraft analytics · Engineering notes

IE 421, University of Illinois Urbana-Champaign, **Group 09**. Advisor Prof. David Lariviere. Updated December 15, 2026.

The **[final report draft](README.md)** is the current project summary. This December 15 snapshot preserves earlier experiments, workstreams, targets and open tasks. For subsequent results, see the [helicopter recovery study](bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows), [skyline comparison](bench/coherent/SKYLINE.md) and [Xeon reruns](bench/results/2026-12-20-xeon.md). [Reproduction guide](REPRODUCING.md) · [Current plan](README_UPDATES.md#current-analytics-plan)

## Contents

1. [Abstract](#1-abstract)
2. [Motivation](#2-motivation)
3. [Goals, targets and scope](#3-goals-targets-and-scope)
4. [Baseline: the Fall 2025 system](#4-baseline-the-fall-2025-system)
5. [Architecture](#5-architecture)
6. [Workstreams](#6-workstreams)
7. [Measurement](#7-measurement)
8. [Correctness](#8-correctness)
9. [Limitations and future work](#9-limitations-and-future-work)
10. [Team and timeline](#10-team-and-timeline)
- [Appendix A: demo video outline](#appendix-a-demo-video-outline)
- [Appendix B: sources](#appendix-b-sources)

---

## 1. Abstract

Group 09 studies how many valid aircraft signals can be recovered from recorded 1090 MHz IQ in noise, multipath and collisions. A seeded generator produces fleet scenarios with per-frame truth. On the November 30 capture the C++ receiver matched 95.82% of readsb's frames and 98.42% of its DF17 frames. On the December 8 paired capture the independent channel union contained 164,645 DF17/18 events, 29.7% above the higher-yield channel. Aligned offline magnitude combining increased synthetic matches from 968 to 1,330 of 6,910 with zero unmatched outputs. On three 10 s real windows C++ and MATLAB agreed on 375 additions to the C++ A/B union. The carrier study found an operator-associated high-offset tail in one recording. Current work focuses on the causes of missed transmissions, coherent channel calibration, and track-aided recovery. The skyline pilot established usable relative RF timing, with visual association and camera timing pending.

### Evidence and remaining validation

| Study | How to interpret the result |
|---|---|
| Synthetic recovery | Match exact bytes and arrival time to SigMF truth. Report wrong payloads, misses and clock error alongside gain. [Generator](REPRODUCING.md#synthetic-iq-generator) |
| Real IQ | A readsb match, a companion antenna match and cross-decoder agreement on one waveform have different evidentiary value. Keep the unverified additions visible. [Single-channel](REPRODUCING.md#november-30-real-iq-results) · [Paired capture](REPRODUCING.md#december-8-paired-capture) |
| Carrier and direction | Separate range-rate Doppler from receiver oscillator error and aircraft offset. Measure calibrated phase against known bearings before interpreting angle of arrival. [Frequency study](REPRODUCING.md#transponder-carrier-frequency-study-method) · [Research tracker](PROFESSOR_FEEDBACK.md#2-dual-rx-beamforming-and-rf-hardware) |
| Skyline | Use independently visible passes to validate time and pixel association after calibrating camera pose. The Spring 2025 interface remains the required demo baseline. [Pilot](REPRODUCING.md#december-9-skyline-pilot) · [UI](bench/group05/README.md#launch) |

## 2. Motivation

Group 09 uses replay and decoder comparison to distinguish true low-SNR recoveries from plausible but unverified candidates. The following notes capture the original motivation for the inherited transport design.

- **Why an aircraft feed stands in for market data.** Aircraft broadcast position, altitude and speed many times a second. Like an exchange feed it is a high-rate stream of small fixed-format messages about many instruments (aircraft), from which a consumer maintains a book (the track table) and fans updates out to subscribers. The same pressures apply: latency, loss, redundant A/B lines, slow consumers, overload, and correctness under all of them.
- **Owning the whole path.** In the Fall 2025 system almost all latency was outside the code one would normally optimize (README_UPDATES.md §1, *Where the time actually goes*):

| Segment | Approximate latency | Controlled by (Fall 2025) |
|---|---|---|
| RF → USB transfer → SDR sample buffer | 10–60 ms (librtlsdr default 256 KB ≈ 55 ms at 2.4 MS/s) | librtlsdr defaults |
| Demodulation and output batching (dump1090/readsb) | 1–100+ ms | another process |
| Decode → state → publish | 1–10 µs | us |
| Database write and poll | 1,000–2,000 ms | Fall 2025 design |

- **Generality.** The same infrastructure is meant to carry Nasdaq ITCH 5.0 (Workstream J, not started).

## 3. Goals, targets and scope

### 3.1 Targets and where we stand

These were the earlier engineering targets from README_UPDATES.md §2. Measurement scope is listed per row. Group 09 evaluates the analytics milestones in the [current plan](README_UPDATES.md#current-analytics-plan).

| Metric | Target (x86-64 benchmark host) | Measured so far | Where | Source |
|---|---|---|---|---|
| Demodulator cost | ≤ 10 cycles/sample (AVX2) | 6.07 ns/sample at 2.4 MS/s, one thread (≈ 3 ns needed) | Laptop | core/README.md *Demodulator* |
| Demodulator sensitivity | ≥ 90% of readsb's valid frames on the same IQ recording | 95.82% (321,722 of 335,768) | Real IQ, 13.5 min | [November 30 comparison](REPRODUCING.md#november-30-real-iq-results) |
| Sample → wire (preamble sample → NIC TX timestamp) | p99 < 5 ms | IQ sample → track state p50 5.2 ms, p99 9.2 ms (6.8 ms blocks); p50 1.2 ms with 1.7 ms blocks. No NIC timestamps | Laptop, synthetic IQ | core/README.md *IQ into the live pipeline* |
| Decode + state update, per frame | p99 < 300 ns | frame in → state updated p50 0.38 µs, p99 1.8 µs at 65k frames/s | Laptop | core/README.md *Indicative numbers* |
| Frame ready → `sendmsg` returns (kernel UDP) | p99 < 10 µs | `send()` p50 750–1,459 ns (medians only) | Laptop VM | core/README.md |
| AF_XDP vs kernel UDP | ≥ 2× lower p99 TX | copy mode equals kernel UDP on send; receive p50 1.71 → 1.13 µs | Laptop VM, veth | core/README.md |
| Shared-memory IPC | p99 < 500 ns | p99 209 ns at 100k msg/s (ring alone) | Laptop | core/README.md |
| Pipeline throughput under replay | ≥ 2 M frames/s | core replay 1.9–2.0 M frames/s; `adsb-live` 1 M frames/s with publishing | Laptop | core/README.md *Overload semantics* |
| ITCH L3 book build | ≥ 20 M msg/s per core | not started | | |
| Frame → browser render | < 100 ms | 69–88 ms median (estimated; render itself not measured) | Laptop, Docker | bench/results/legacy-baseline/README.md |

Benchmark-host reruns remain available for subsequent transport characterization.

### 3.2 Scope tiers and status

These tiers come from the earlier pipeline plan. The [current team roles](TEAM.md) track the analytics work.

| Tier | Item | Status |
|---|---|---|
| Must | A: SIMD demodulator | Measured on synthetic IQ and one real capture. The 90% recall target was met on that capture. The 10-cycle target and live acquisition timing are open. |
| Must | C: decoder | TC 29/31, Comm-B and optional single-bit repair. Real-traffic field comparison completed. Position recovery is 99.998% of readsb's positions (99.93% of ours are readsb's), against a 99.9% target. |
| Must | D: track state | Built |
| Must | E: multicast feed with gap recovery (kernel UDP) | Built |
| Must | F: overload semantics | Built and tested to 10× saturation |
| Must | G: record/replay/measurement with baselines | Built; before/after benchmark on the laptop; final numbers `TODO (benchmark host)` |
| Should | B: A/B arbitration | Built and evaluated on synthetic lines and simultaneous real IQ. [December 8 capture](REPRODUCING.md#december-8-paired-capture) |
| Should | E: AF_XDP | Built, both sides, copy mode; zero-copy `TODO (benchmark host)` |
| Should | E: hardware timestamps and PTP | Not built (on hold) |
| Should | E: shared-memory IPC | Built |
| Should | F: conflated feed | Built |
| Should | H: TLA+ and memory-model testing | Built |
| Should | I: noisy-neighbor isolation with minimal camera fusion | RF replay pilot complete. Camera alignment and isolation experiments are open. |
| Could | J: ITCH 5.0 L3 book | Not started |
| Could | E: io_uring transport | Built (publisher side) |
| Could | H: deterministic simulation testing | Built, per-push and nightly in CI |
| Added (§22) | IQ scenario generator for testing SDRs | Built and checked against readsb and the MathWorks receiver on synthetic IQ |
| Added (§22) | Transponder frequency-stability study | Method built and checked on synthetic IQ; the study `TODO (real recordings)` |

## 4. Baseline: the Fall 2025 system

**System.** RTL-SDR → dump1090 → SBS-1 text → Python streamer (100-record batches, 1 s flush) → Supabase Postgres → Node/Express → browser polling every 2 s (README_UPDATES.md §1; [FALL2025_README.md](FALL2025_README.md), [PROJECT_REPORT.md](PROJECT_REPORT.md)).

**How it was measured.** `bench/legacy/` runs the system as delivered (git tag `fall2025-final`) in Docker on synthetic traffic with ground truth, through readsb v3.16.21, and matches every shown position to the frame it came from (bench/legacy/README.md). Postgres is local, so latencies are a lower bound on the deployed system.

**Measured problems** (bench/results/legacy-baseline/README.md, laptop, 50–6,000 aircraft):

| Problem | Measurement |
|---|---|
| Latency designed in: batch flush, database round trip, 2 s poll | Frame → visible on the map 1.07–1.57 s median, 2.05–2.88 s p99 |
| Most data discarded: one SBS message per aircraft per second, of any type | 17% of transmitted positions reach the database |
| Stale and inaccurate map | Shown position 1.8–2.2 s old (median, p99 about 12.5 s); 454–517 m from the aircraft's real position (median) |
| Throughput was not the problem | At 6,000 aircraft (24,200 frames/s): streamer 25% of a core, no backlog |
| Committed schema incomplete | `aircraft_position_history` missing from `ads-b-receiver/schema.sql`: a fresh deployment fails every batch insert |

`TODO (benchmark host)`: rerun `bench/legacy/run.sh` (lab step `legacy`) for the final before/after table.

## 5. Architecture

`TODO (write)`: a diagram of what was built, from README.md *How it fits together* and README_UPDATES.md §4, marking what is built and what is planned.

```
receiver software ──Beast TCP─────────▶ adsb-live: decode + track state (C++)
  or IQ file/stdin → adsb-live --iq (own demodulator; A/B: --b-port / --iq-b)
                                              │  sequenced feed: kernel UDP multicast, io_uring, AF_XDP, or shared memory
                                              │  + retransmit (UDP) and snapshot (TCP) servers for gap recovery
                                              │  + optional conflated feed (--conflate)
                                              ▼
                       subscribers (C++ adsb-feed-cli, shared-memory readers)
                       adsb-gateway (Node) ──WebSocket, conflated per client──▶ Group 09 dashboard
```

Topics to cover:
- hot-path rules (README_UPDATES.md §4): one pinned thread per stage, SPSC rings, no allocation after startup, no locks or exceptions, fixed-size POD messages, event time instead of wall time;
- the feed protocol (MoldUDP64-style; [protocol/feed_spec.md](protocol/feed_spec.md)): one JSON schema generating C++, JavaScript and Python, 72-byte `TrackUpdate` in feed v1;
- the naive baseline build (`naive-baseline` preset): the same code with mutex queues and `std::unordered_map`;
- planned: live integration with the supervisor's receiver, hardware timestamps, camera fusion and ITCH. The direct `librtlsdr` lab input is implemented and exercised with a test device.

## 6. Workstreams

Each subsection: what was built, how it was verified, results, limitations. Owners from [TEAM.md](TEAM.md).

### 6.1 Workstream A: RF ingest, IQ generator and demodulator

**Built.** `adsb-iqsynth` (synthetic 1090 MHz IQ with Doppler, multipath, the radio horizon, collisions and receiver impairments; SigMF with per-message truth); `adsb-demod` (gate, preamble at 5 phases, half-bit slicer plus a Viterbi sequence detector, matched-filter timing; four-wide SIMD, output byte-identical to the scalar version); `adsb-live --iq` (paced IQ reader, block ring that drops and counts whole blocks). Source: core/README.md *Synthetic IQ*, *Demodulator*, *IQ into the live pipeline*.

**Verified.** `test_iq.cpp`, `test_demod.cpp`, `test_iq_source.cpp`; pinned cross-platform hashes; `fuzz_demod`; `check-iq.sh`, `check-demod.sh`, `check-iq-live.sh` in CI job `iq`, scored against the generator's truth and pinned readsb; independent reviews and mutation testing (core/README.md *How correctness is checked*).

| Result | Value | Where | Source |
|---|---|---|---|
| readsb on the generator's files, clean 15–30 dB | 98.8% decoded, timestamps within 0.28 µs | Synthetic | core/README.md |
| Ours vs readsb, messages (busy / weak / impaired / multipath) | 6,332 / 6,257; 1,136 / 1,029; 2,462 / 2,391; 1,364 / 1,134 | Synthetic | core/README.md |
| DF17 matched, baseline synthetic IQ | adsb-demod 2,746; MathWorks 2,571; truth 3,417 | Synthetic | [MATLAB comparison](bench/matlab/README.md) |
| MATLAB weak-signal misses with no accepted preamble within 1.67 µs of truth | 8,677 of 9,413 across three seeds | Synthetic | [MATLAB diagnostics](bench/matlab/README.md#diagnostic-results) |
| Start-time error | ≤ 0.14 samples (0.06 µs); readsb 0.54 | Synthetic | core/README.md |
| Speed, 2.4 MS/s, one thread | 6.07 ns/sample (69× real time); readsb 5.35 ns | Laptop | core/README.md |
| IQ sample → track state, 1.7 / 6.8 / 27.3 ms blocks | p50 1.2 / 5.2 / 20 ms | Laptop | core/README.md |
| IQ sample → feed datagram sent, 1.7 / 6.8 / 27.3 ms blocks | p50 1.09 / 4.56 / 16.0 ms, p99 1.98 / 8.40 / 29.5 ms (model: half a block + one block's demodulation, 0.99 / 3.95 / 15.8 ms); subscriber +75 µs | Paced replay of 120 s of recorded IQ on a laptop | [IQ into the live pipeline](REPRODUCING.md#iq-into-the-live-pipeline) |
| Sensitivity vs readsb on a real recording | 95.82% overall, 98.42% DF17 | Real IQ, 13.5 min | [November 30 comparison](REPRODUCING.md#november-30-real-iq-results) |
| DF17 matched on the first minute of real IQ | C++ 5,126; MathWorks 3,897; readsb 5,218 | Real IQ, 60 s | [MATLAB comparison](bench/matlab/README.md#real-iq-comparison) |
| MathWorks real-capture DF17 misses before bit decoding | 859 of 1,321 had no accepted preamble within 1.67 µs of the readsb frame | Real IQ, 60 s | [Real-capture diagnostics](bench/matlab/README.md#real-capture-diagnostics) |
| Receiver-to-host acquisition timing | `TODO (live output of the supervisor's receiver)` | | [Capture setup](REPRODUCING.md#november-30-real-iq-results) |
| USB transfer-size sweep on an RTL-SDR | `TODO (separate lab input)` | | |
| Speed in cycles/sample on AVX2 | `TODO (benchmark host)` | | |

**Limitations.** The November 30 single-channel comparison measures overlap with readsb. Paired captures and controlled synthetic results provide complementary evidence. The live `librtlsdr` path still needs a physical dongle run, and the 10-cycle target needs a benchmark-host measurement. The generator includes Mode A/C replies, optional aircraft transmit-antenna patterns and single-edge terrain diffraction. Aircraft attitude, measured airframe patterns and terrain reflections remain open. The MATLAB comparison covers DF17, and the stock example exceeded its candidate capacity on the synthetic 600-aircraft case.

### 6.2 Workstream A (study): transponder frequency stability

**Built.** `adsb-carrier` (per-message carrier estimate once a message is decoded, Doppler from the decoded track) and `core/scripts/carrier-study.py` (receiver error and drift, per-aircraft offset, drift and Allan deviation, groups by type). Source: core/README.md *Transponder frequency study*.

**Verified.** `check-carrier.sh` (11 checks, CI job `iq`) against generator scenarios with known offsets, drifts, Doppler and receiver error.

| Result | Value | Where | Source |
|---|---|---|---|
| Per-message frequency error | p50 23 Hz, p95 117 Hz | Synthetic | core/README.md |
| Per-aircraft offset / drift error | p50 6 Hz / 0.08 Hz/s | Synthetic | core/README.md |
| Doppler error | p50 0.4 Hz | Synthetic | core/README.md |
| Corrected carrier offsets, first study | 30 of 105 aircraft in the high-offset group (+33 to +224 kHz). A later join found an operator association. | November 30 real IQ | [Carrier study](core/README.md#transponder-frequency-study-readme_updatesmd-225) |

**Limitations.** Absolute offsets need a GPS-disciplined or calibrated receiver; multipath is the largest error; phase-incoherent transmitters are listed, not measured.

### 6.3 Workstream B: A/B line arbitration

**Built.** `Arbiter` (`core/include/adsb/ingest/arbiter.hpp`): first copy of each frame forwarded, per-line contribution, win margin, relative radio clock; in `adsb-live` (`--b-port`, `--iq-b`) and `adsb-replay --arbitrate`. Source: core/README.md *A/B line arbitration*.

**Verified.** `test_arbiter.cpp` (ground truth, brute-force model), `check-ab.sh` (22 checks, CI job `ab`), review and mutation testing.

| Result | Value | Where | Source |
|---|---|---|---|
| Two synthetic IQ receivers | 744 copies matched exactly; union 1,138 frames, 16% over the better line | Synthetic | core/README.md |
| Relative radio clock | +20.000 ppm recovered (true +20) | Synthetic | core/README.md |
| Cost | about 25 ns per frame | Laptop | core/README.md |
| Paired real receivers | 52,682 exact common DF17/18 copies, 164,645 unique events, relative clock-fit p99 97 ns | December 8 paired IQ | [Reproduction](REPRODUCING.md#december-8-paired-capture) |

**Limitations.** The linear clock model assumes a stable relative rate across the recording.

Aniket's offline coherent diversity prototype added 93 truth-matched DF17
emissions beyond A/B plus magnitude diversity across three synthetic paired
fixtures. The pipeline measures relative timing and frequency, scans four
phase hypotheses, and retains the single-channel events. Angular projection
was evaluated with known synthetic geometry and hardware phase. Absolute
bearing on real recordings still needs independent calibration. [Methods and results](bench/coherent/README.md)

Across 25 additional December 9 windows, the two receivers together
decoded **610,361 clean DF17 replies** from 544 ICAO addresses. The
steered sum gained a median 0.52 dB over the stronger receiver on the
82,792 replies with all three SNR estimates. We also decoded combined
IQ for three aircraft selected in the first 24 seconds of the first
window. Over the next 72 seconds, merging the beam outputs with both
receivers increased the count from 1,139 to **1,158**. The five beams
alone missed four individual-channel replies. MATLAB reproduced all 19
additions on combined IQ and two on time-cued RX1 snippets as well.
[December 9 tests and limitations](bench/coherent/DEC09_BATCH.md)

### 6.4 Workstream C: Mode S decoder

**Built.** DF0/4/5/11/16/17/18/20/21/24, ADS-B TC 0–22, 28, 29, 31, Comm-B registers 1,0 1,7 2,0 3,0 4,0 5,0 6,0 (inferred), optional single-bit repair (`--fix`). Source: core/README.md.

**Verified.** Published vectors (*The 1090 MHz Riddle*, pyModeS), synthetic frames for every format, `fuzz_decoder`, an independent review against pyModeS and readsb, mutation testing (40/40). Position-by-position comparison with readsb: `bench/legacy/compare-positions.sh`.

| Result | Value | Where | Source |
|---|---|---|---|
| Decode one DF17 frame | 22 ns | Laptop | core/README.md |
| Positions vs readsb (1,000 aircraft, 60 s) | 0.9964 of readsb's; 0.9994 with `--fix`; 0 unexplained | Synthetic | bench/legacy/README.md |
| Agreement with readsb on real traffic (target ≥ 99.9%) | All 1.15 million compared field values agreed. C++ recovered 99.998% of readsb's positions after excluding repeated positions; 99.93% of ours are readsb's. | Real Beast traffic, 40 min | [Decoder comparison](bench/legacy/README.md#on-real-traffic) |

**Limitations.** TC 29 subtype 0, DF19 and other Comm-B registers remain open. The track engine uses confirmed BDS 6,0 heading and indicated airspeed for aircraft without recent ADS-B air data. The real-traffic comparison supports the 25 ft encoding for GNSS height. See [decoder and track limits](core/README.md#limits-and-next-steps) and the [real-traffic comparison](bench/legacy/README.md#on-real-traffic).

### 6.5 Workstream D: track state engine

**Built.** Open-addressing track store (64-byte hot record, backward-shift deletion), CPR pairing, duplicate filter, out-of-order rejection, plausibility check, timing-wheel expiry; `nic`, heading and airspeed for feed v1. Source: core/README.md.

**Verified.** Randomized differential test against `std::unordered_map`; end to end against the generator's ground truth (zero phantom tracks, positions within 12 m); determinism check across builds and compilers.

| Result | Value | Where | Source |
|---|---|---|---|
| Track lookup, 4,000 aircraft | flat 2.4 ns vs `unordered_map` 8.1 ns | Laptop | core/README.md |
| Insert + erase churn | flat 19–28 ns vs 190–210 ns | Laptop | core/README.md |
| Full engine per frame, 300 aircraft | 118 ns flat vs 124 ns naive | Laptop | core/README.md |
| Same at 10,000 aircraft | `TODO (benchmark host)` | | |

**Limitations.** NACp, SIL and NUCp decoded but not carried on the feed.

### 6.6 Workstream E: feed distribution and transports

**Built.** Publisher (sequencing, batching while busy, heartbeats, end of session), retransmit and snapshot servers, `SubscriberCore` / `SubscriberClient`; transports: kernel UDP, io_uring (publisher), AF_XDP (both sides, copy mode, XDP program loaded without libbpf), shared-memory ring. Source: core/README.md, protocol/feed_spec.md.

**Verified.** TLA+ model (`spec/`), unit tests per subscriber rule, `check-feed.sh` over every transport, `check-shm.sh`, GenMC models of the shm slot protocol, deterministic simulation (§8), fuzzing.

| Result | Value | Where | Source |
|---|---|---|---|
| Publish → applied, UDP loopback unicast | p50 49 µs, p99 79 µs | Laptop | core/README.md |
| Shared-memory ring, write → read | p50 125 ns, p99 209 ns | Laptop | core/README.md |
| `send()` p50: kernel / io_uring SQPOLL / no SQPOLL | 1,459 / 208 / 1,625 ns | Laptop VM | core/README.md |
| Receive over veth: kernel `recv()` / AF_XDP, send → recv p50 | 1.71 / 1.13 µs | Laptop VM | core/README.md |
| All transports, same histograms, pinned cores | `TODO (benchmark host)` (template in §7.4) | | |
| AF_XDP zero-copy | `TODO (benchmark host)` | | |

**Limitations.** No hardware timestamps or PTP; IPv4 only; one AF_XDP subscriber per device queue; blocking snapshot fetch in the C++ subscriber (core/README.md *Limits*).

### 6.7 Workstream F: overload semantics and conflation

**Built.** A defined policy at each boundary (drop and count at the input, lossless inside, never block on the network, conflation toward browsers); `--overload`, `--max-queue`; publisher batching while busy; the conflated feed (`--conflate`). Source: core/README.md *Overload semantics*.

**Verified.** `check-overload.sh` (25 checks: 0.5×, 2×, 10× saturation and a burst), `check-conflate.sh` (23 checks), CI jobs `overload`, `conflate`.

| Result | Value | Where | Source |
|---|---|---|---|
| Loss at 0.5× / 2× / 10× saturation | 0% / 50% / 90%, all at the input boundary and counted | Laptop | core/README.md |
| `adsb-live` with publishing, batching while busy | keeps up at 1 M frames/s (queue wait p99 24 µs); 4.4% dropped and counted at 2 M | Laptop | core/README.md |
| Conflated feed at 10 Hz | carries 96% of the full feed's updates on ADS-B traffic (it caps per-aircraft rates more than it saves bandwidth) | Laptop | gateway/README.md *Limits* |
| Saturation points on the host | `TODO (benchmark host)` | | |

**Limitations.** No live SDR source behind the IQ ring yet; `adsb-live`'s state thread spins when idle.

### 6.8 Workstream G: record, replay and measurement

**Built.** `.adsbrec` recording format, deterministic replay (inline and two-thread), synthetic traffic with ground truth (`adsb-synth`), the naive baseline build, latency histograms, the before/after harness (`bench/legacy/`), the benchmark-host suite (`bench/lab/run.sh`). Source: core/README.md, bench/legacy/README.md, bench/lab/README.md.

**Verified.** `check-determinism.sh` across speeds, threading, naive build and compilers (CI job `determinism`).

| Result | Value | Where | Source |
|---|---|---|---|
| Frame → map in the browser, Fall 2025 vs new (est.) | 1.10–1.59 s vs 69–88 ms | Laptop, Docker | bench/results/legacy-baseline/README.md |
| Frame → WebSocket at the browser | 4.8–30 ms (mostly readsb's output buffer) | Laptop | same |
| Positions reaching the map | 17% vs 76–78% | Laptop | same |
| Map error vs truth | 461–540 m vs 66–69 m | Laptop | same |
| Receive → track state inside `adsb-live` | 33–67 µs p50 | Laptop | same |
| Tails (p99, p99.9) | unreliable on the laptop (host stalls detected) | | bench/results/legacy-baseline/report.md |
| Final before/after table | `TODO (benchmark host)` | | |

**Limitations.** The browser columns are estimates (render not measured); readsb stays in the "after" path until the demodulator replaces it live; the committed sweep ran `adsb-live` with the old one-datagram-per-update default.

### 6.9 Workstream H: correctness and verification

Summary in §8.

### 6.10 Workstream I: noisy neighbor and camera fusion

Aniket connected the Spring 2025 Group 05 Cesium viewer to the existing
gateway and verified decoded IQ replay, paced IQ input, and replay-end track
deletion in Chromium. The same 829 Beast messages from 12 aircraft loaded
through Group 24's Parquet and PostgreSQL tools on a disposable database.
The GUI consumes the track feed and Group 24 provides the archival path.
[Dashboard integration and source credits](bench/group05/README.md)

The December 9 RF pilot produced 115 tracks with positions. Initial alignment by recording start is provisional. Verify phone and recorder timestamps, calibrate camera pose with landmark correspondences, and use independently labeled aircraft passes to score temporal and pixel error. The demo baseline is the prior Spring 2025 UI. [Pilot](REPRODUCING.md#december-9-skyline-pilot) · [UI status](bench/group05/README.md#launch)

### 6.11 Workstream J: Nasdaq ITCH 5.0 L3 book

Not started. Planned (README_UPDATES.md §14): a full-day ITCH file through our MoldUDP64 stack, book invariants, ≥ 20 M msg/s per core. Needs only public sample files.

### 6.12 Web gateway and Group 09 dashboard

The [gateway](gateway/README.md) streams tracks to the [Group 09 dashboard](bench/group05/README.md#launch) over WebSockets and serves the existing REST API from memory. The [Fall 2025 UI](archive/fall-2025/README.md) is archived. The historical browser timing below applies to the retired map.

**Verified.** Node tests (subscriber rules and simulation, WebSocket framing, fan-out, flow control, `live-feed.js` against a real gateway); `check-gateway.sh` (26 checks, CI job `gateway`); mutation testing (30/31).

| Result | Value | Where | Source |
|---|---|---|---|
| Publish → gateway book | p50 40 µs | Laptop | gateway/README.md |
| Publish → WebSocket client (Node) | p50 95 µs, p99 about 2 ms | Laptop | gateway/README.md |
| Slow client (3 ms per frame), window 8 vs no flow control | p50 19–25 ms vs > 1 s behind (max 18.6 s) | Laptop | gateway/README.md |
| Archived map, 150 aircraft | markers 0 m from the latest position, one render 8 ms | Laptop | gateway/README.md |
| Render to pixels, frame rate | `TODO (benchmark host)`: not measured | | |

**Limitations.** No TLS or authentication; no Postgres history in the gateway (cones and collisions use its 200-point trails); the staged viewer can use bundled imagery.

## 7. Measurement

The [dual Xeon measurements](bench/results/2026-12-20-xeon.md) cover replay, overload, saturation, shared memory, demodulation and UDP loopback. They include the initial failed checks and the subsequent reruns on a shared host. Each CPU pair had one core rerun, so the results are preliminary.

### 7.1 Method

`TODO (write)`, from README_UPDATES.md §11.3: timestamp points, histograms (p50, p90, p99, p99.9, p99.99, max), coordinated omission (latency from the intended send time), warm-up, ≥ 5 runs per configuration, pinned frequency, isolated cores, host configuration recorded with every result. Describe the host: `TODO (benchmark host)` (from `host.json` of the lab run).

### 7.2 Tail analysis

Every p99.9 and max value explained, not just reported (README_UPDATES.md §11.6). Tools: `perf`, `perf sched`, `ftrace`, `bpftrace`, `/proc/interrupts`. `TODO (benchmark host)`.

| Stage | p50 | p99 | p99.9 | max | Outlier class | Cause (evidence) | Fix or mitigation |
|---|---|---|---|---|---|---|---|
| | | | | | | | |

### 7.3 PGO and ablation

Each optimization turned off one at a time (README_UPDATES.md §11.5), plus profile-guided optimization. `TODO (benchmark host)`.

| Configuration | Decode + state per frame (p50 / p99) | Replay throughput (frames/s) | Cycles/frame | Δ vs full build |
|---|---|---|---|---|
| Full build | | | | |
| + PGO | | | | |
| Naive queues (mutex) | | | | |
| Naive table (`unordered_map`) | | | | |
| Unpinned threads | | | | |
| … | | | | |

### 7.4 Transports on one histogram

From `bench/lab/run.sh` steps `transports` and `xdp`, alternated round by round. `TODO (benchmark host)`.

| Transport | `send()` p50 / p99 | send → recv p50 / p99 / p99.9 | Loss | Cores busy |
|---|---|---|---|---|
| kernel `sendto()` → `recv()` | | | | |
| io_uring SQPOLL | | | | |
| io_uring, no SQPOLL | | | | |
| AF_XDP copy mode | | | | |
| AF_XDP zero-copy | | | | |
| AF_XDP receive | | | | |
| Shared-memory ring (same host) | | | | |

### 7.5 10,000-aircraft load

`adsb-synth --aircraft 10000` through replay, `adsb-live` and the gateway. `TODO (benchmark host)`.

| Stage | Frames/s | p50 | p99 | p99.9 | CPU | Drops |
|---|---|---|---|---|---|---|
| Replay, decode + state | | | | | | |
| `adsb-live` → feed | | | | | | |
| Feed → gateway → WebSocket | | | | | | |
| Browser render | | | | | | |

### 7.6 Noisy-neighbor isolation matrix

README_UPDATES.md §13.1. `TODO (benchmark host)` (needs RDT for the CAT/MBA rows).

| Configuration | p50 | p99 | p99.9 | max |
|---|---|---|---|---|
| Pipeline alone | | | | |
| + neighbor, no isolation | | | | |
| + core isolation | | | | |
| + CAT (L3 partition) | | | | |
| + MBA | | | | |
| + IRQ affinity | | | | |

## 8. Correctness

Source: core/README.md *How correctness is checked*, spec/README.md, spec/memory-model/README.md.

| Technique | Applied to | Result |
|---|---|---|
| TLA+ / TLC | Gap recovery: loss, duplication, reordering, NAK, snapshot | `MC.cfg` passes (1,457,453 states); the no-snapshot variant fails liveness as intended |
| GenMC (RC11) | SPSC ring and shm slot protocol | 6 correct models verify, 20 mutants caught; found a lap-resume bug (fixed) |
| Stress on hardware | Both rings, x86 and ARM | 60 s per CI run, 0 violations |
| Deterministic simulation | Publisher, recovery, subscribers on a simulated network and clock | 200,000 quick and 5,000 deep worlds pass; 40,000 new seeds per CI run, nightly sweep; found four subscriber defects (fixed in C++ and JS) |
| Fuzzing | Beast, decoder, packets, feed, demodulator, carrier | libFuzzer in CI, 60 s per target |
| Differential oracles | Decoder and demodulator vs readsb; IQ generator vs readsb | See §6.1, §6.4 |
| Determinism hash | Full replay across speeds, threading, builds, compilers | CI job `determinism` |
| Sanitizers | Whole test suite | ASan + UBSan, TSan, GCC and Clang, `-Werror` |
| Mutation testing | Most modules | Planted bugs caught by the tests (counts per module in core/README.md) |
| Independent review | Each substantial change | Real bugs found and fixed (listed in core/README.md) |

`TODO (write)`: the bugs these methods found that ordinary tests did not, as the report's evidence that the methods pay off.

## 9. Limitations and future work

`TODO (write)`. Collect the per-workstream limitations above, then:
- hardware still needed for benchmark-host timing, zero-copy NIC tests, live timing on the supervisor's receiver, coherent array calibration, and camera fusion. The optional RTL-SDR USB sweep has its own lab setup. [Hardware requirements](REPRODUCING.md#what-needs-hardware)
- RF/video fusion needs independent visible-aircraft validation. Camera and receiver clocks have separate error budgets. Hardware timestamping of feed packets and ITCH remain historical workstreams.
- stretch goals (README_UPDATES.md §15): backtester, FPGA, multilateration (the arbiter's relative clock is groundwork).

## 10. Team and timeline

### 10.1 Team and roles

From [TEAM.md](TEAM.md).

| Role | Owner(s) | Workstreams |
|---|---|---|
| 1. RF and demodulation | Aniket (`S-Anikett`), Philip (`philipwestling`) | A, B |
| 2. Decoder, track state, exchange data | Daniel (`dsiegal11`) | C, D, J |
| 3. Feed transports and verification | Ryan (`ryan-air`) | E, F, H |
| 4. Measurement, isolation, UI, report | open | G, I, M7–M8 |

See [TEAM.md](TEAM.md) for the current role assignments and coordination, and the merged pull requests for individual contributions.

### 10.2 Milestones

These are the earlier engineering milestones from README_UPDATES.md §19. The [current plan](README_UPDATES.md#current-analytics-plan) tracks analytics delivery.

| Milestone | Exit criteria (plan) | Status |
|---|---|---|
| M0 Foundations | CMake, CI, SPSC ring, clock, histogram; hardware checks; feed spec | |
| M1 Demodulator + decoder | ≥ 90% of readsb on IQ recordings, live acquisition timing, decoder ≥ 99.9% agreement, fuzzers in CI | IQ target met on one capture, fuzzers run in CI, and the real-traffic position agreement target met (99.998% of readsb's positions, 40 min). Live acquisition timing is open. |
| M2 Track state + A/B | Open-addressing table with expiry; two-line arbitration live | |
| M3 Feed (kernel UDP) | Publisher, recovery servers, feed-cli, gateway; TLA+ checks | |
| M4 Measurement + overload | Determinism hash in CI; 10k aircraft; naive baseline; overload 2× and 10×; conflated feed; first benchmark report | |
| M5 Transports and isolation | AF_XDP, shared memory, hardware timestamps; noisy-neighbor matrix; minimal fusion | |
| M6 ITCH L3 book | Full-day file through MoldUDP64; invariants; throughput | |
| M7 Tuning and tail analysis | PGO and ablation; every p99.9 class explained; targets met or gap explained; DST nightly | |
| M8 Final | Final report, demo video, reproducible instructions | |

---

## Appendix A: demo video outline

| Sequence | Demonstration | Evidence |
|---|---|---|
| 1. Generate a controlled scene | Create seeded IQ with multiple aircraft, overlapping replies and Doppler. Show the associated SigMF truth. | [Generator quick start](README.md#get-started) |
| 2. Recover frames from noisy IQ | Compare a baseline with one isolated improvement. Show matched, missed, unverified and false outputs with the input and reference clearly labeled. | [Single-channel comparison](REPRODUCING.md#real-iq-demodulator-comparison) |
| 3. Show calibrated beamforming | On one recorded pass, compare individual channels, their frame union, magnitude combining and a phase-steered beam. Report SNR and corroborated recoveries. | [Coherent prototype](bench/coherent/README.md) · [Planned measurements](REPRODUCING.md#rf-evidence-for-the-skyline-demo) |
| 4. Show aircraft in the skyline | Associate a visible aircraft with its track. Show a site-specific RF ray trace and the number and identities of decoding receivers and channels. Include per-channel SNR, estimated carrier frequency, frequency standard deviation, timing uncertainty and match confidence. | [Skyline pilot](REPRODUCING.md#december-9-skyline-pilot) · [Required UI baseline](bench/group05/README.md#launch) |

Use a clear, isolated pass with independent visual confirmation before presenting camera alignment as measured. The RF track replay can be shown while the camera and Spring UI stages are pending.

## Appendix B: sources

| Topic | File |
|---|---|
| Plan, goals, tiers, timeline | [README_UPDATES.md](README_UPDATES.md) |
| Roles and status | [TEAM.md](TEAM.md) |
| Supervisor requests and references | [PROFESSOR_FEEDBACK.md](PROFESSOR_FEEDBACK.md) |
| How to reproduce every number | [REPRODUCING.md](REPRODUCING.md) |
| C++ pipeline, results, correctness | [core/README.md](core/README.md) |
| Feed protocol | [protocol/feed_spec.md](protocol/feed_spec.md) |
| TLA+ model | [spec/README.md](spec/README.md) |
| GenMC models | [spec/memory-model/README.md](spec/memory-model/README.md) |
| Gateway | [gateway/README.md](gateway/README.md) |
| Before/after method | [bench/legacy/README.md](bench/legacy/README.md) |
| Before/after results | [bench/results/legacy-baseline/README.md](bench/results/legacy-baseline/README.md), [report.md](bench/results/legacy-baseline/report.md) |
| Benchmark-host suite | [bench/lab/README.md](bench/lab/README.md) |
| Fall 2025 system | [FALL2025_README.md](FALL2025_README.md), [PROJECT_REPORT.md](PROJECT_REPORT.md) |

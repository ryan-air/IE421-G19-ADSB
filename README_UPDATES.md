# Group 09 Project Plan and Updates

IE 421, University of Illinois Urbana-Champaign. Updated December 20, 2026.

The [final report draft](README.md) presents the project and measured results.
Use this file to find [current priorities](#current-analytics-plan), the
[repository layout](#16-repository-layout) and the original workstream numbers.

## Current analytics plan

The project studies how many valid aircraft signals can be recovered from real noise, interference and collisions. The evidence comes from controlled synthetic IQ, recorded single- and dual-channel IQ, and independent decoder comparisons. Track quality, repeatable RF measurements, and a well-aligned skyline demo support the recovery work. Feed timing remains a supporting engineering measurement.

| Priority | Deliverable | Current evidence and next milestone |
|---|---|---|
| 1 | Weak-signal recovery on held-out IQ | In the [five-path comparison](core/bench/RECOVERY_COMPARISON.md), SIC added the most candidates beyond default. A [longer scan after weak-bit repairs](bench/coherent/DEC09_BATCH.md#why-bounded-repair-skipped-nine-clean-replies) restored all nine missing December 9 replies. Check unresolved additions against an independent receiver. |
| 2 | Dual-channel recovery and direction | The [December 14 helicopter replay](bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows) gained 62 broadcasts over the 745 heard on either channel. Excluding all single-channel matches in both decoders leaves 61 additions. Check the fitted antenna geometry and hardware phase against a surveyed installation before claiming absolute bearing. |
| 3 | Scenario generator and calibrated frequency analytics | November settings approximated the main carrier spread on [December 9](bench/coherent/DEC09_BATCH.md#traffic-and-carrier-measurements). Check the updated traffic mix against the same DF0 and DF17 rates, high-offset tail and drift. |
| 4 | Skyline association and RF demonstration | A [camera fit using three aircraft](bench/coherent/SKYLINE.md#camera-fit-and-candidate-checks) put N4174L within 10 pixels of a candidate light in 100 of 104 frames. Verify the identity and clock alignment on another clip. Compare [replay measurements](bench/group05/README.md#full-pass-rf-statistics) with [modeled paths](bench/coherent/TRACK_PASS.md#per-reply-rf-evidence). |

The [six-second forecast evaluation](bench/results/kalman-forecast-pilots/turn-default/README.md#accuracy-and-calibration)
and [dual Xeon reruns](bench/results/2026-12-20-xeon.md#core-reruns) cover separate tracking and performance questions.
The [Centennial study](bench/group05/README.md#centennial-collision-replay) uses published surveillance reports and runs separately from the radio replay.

On synthetic inputs, report exact payload and time matches, false outputs, distinct aircraft, and timestamp error by SNR and overlap. On recorded IQ, give each decoder and channel its own counts and state what evidence verifies a candidate. A shared frame is corroboration. Candidates seen only by one path need separate reporting. Use the [professor feedback tracker](PROFESSOR_FEEDBACK.md) for experiments, references and open questions, [TEAM.md](TEAM.md) for owners, and [SETUP.md](SETUP.md) for commands.

## Earlier engineering plan

The Fall 2025 UI described in this historical plan is [archived](archive/fall-2025/README.md). Use [Group 09’s dashboard](bench/group05/README.md#launch) for current work. It builds on the original Spring 2025 renderer by Group 05.

Sections 1–15 and 17–21 retain the original proposals, targets and timeline.
Some features, including the FPGA decoder and exchange project, remained proposals.
Section 16 lists the current code. [Section 22](#22-professor-feedback-and-progress-november-2026) records the change in focus.

1. [Where We Are Starting From](#1-where-we-are-starting-from)
2. [Goals, Targets, and Non-Goals](#2-goals-targets-and-non-goals)
3. [Scope Priorities](#3-scope-priorities)
4. [Target Architecture](#4-target-architecture)
5. [Workstream A — RF Ingest and SIMD Demodulator](#5-workstream-a--rf-ingest-and-simd-demodulator)
6. [Workstream B — A/B Line Arbitration](#6-workstream-b--ab-line-arbitration)
7. [Workstream C — Mode S Decoder](#7-workstream-c--mode-s-decoder)
8. [Workstream D — Track State Engine](#8-workstream-d--track-state-engine)
9. [Workstream E — Feed Distribution and Transports](#9-workstream-e--feed-distribution-and-transports)
10. [Workstream F — Overload Semantics and Conflation](#10-workstream-f--overload-semantics-and-conflation)
11. [Workstream G — Record, Replay, and Measurement](#11-workstream-g--record-replay-and-measurement)
12. [Workstream H — Correctness and Verification](#12-workstream-h--correctness-and-verification)
13. [Workstream I — Noisy Neighbor and Camera Fusion](#13-workstream-i--noisy-neighbor-and-camera-fusion)
14. [Workstream J — Exchange Data: Nasdaq ITCH 5.0 L3 Book](#14-workstream-j--exchange-data-nasdaq-itch-50-l3-book)
15. [Stretch Goals](#15-stretch-goals)
16. [Repository Layout](#16-repository-layout)
17. [Toolchain and Dependencies](#17-toolchain-and-dependencies)
18. [Hardware and Test Environments](#18-hardware-and-test-environments)
19. [Timeline and Milestones](#19-timeline-and-milestones)
20. [Risks and Mitigations](#20-risks-and-mitigations)
21. [Open Decisions](#21-open-decisions)
22. [Professor Feedback and Progress (November 2026)](#22-professor-feedback-and-progress-november-2026)

---

## 1. Where We Are Starting From

The Fall 2025 system ([ads-b-receiver/adsb_streamer_optimized.py](ads-b-receiver/adsb_streamer_optimized.py), [ads/server.js](archive/fall-2025/ads/server.js)) works like this:

```
RTL-SDR ─▶ dump1090 ──SBS-1 text (TCP 30003)──▶ Python streamer ──batch CSV COPY──▶ Supabase Postgres
                                                                                        │
                                   Browser ◀──HTTP poll every 2 s── Node/Express (2–3 s cache)
```

| Property | Fall 2025 system | Why it matters for this project |
|---|---|---|
| Demodulation | dump1090 (a separate process) | The largest latency in the system is not ours to control or measure |
| Input format | SBS-1 text, already decoded | We never see raw samples, frames, CRC, or timing |
| Language | Python and Node.js | GC, interpreter overhead, allocation on every message |
| Buffering | 100-record batches, flushed every 1 s | Latency goes into the database by design |
| Distribution | Database plus HTTP polling | One-to-many fan-out goes through a database |
| End-to-end latency | About 1–2.2 s, frame to screen (report's data-flow example) | This is our "before" number |
| Measurement | Throughput only | No per-stage latency and no tail analysis |
| Reproducibility | None | Results cannot be re-run |

### Where the time actually goes

This latency budget describes the Fall 2025 Pi/RTL-SDR setup and explains why the project owns the radio path. The supervisor's current ADS-B recording uses a non-USB capture path. The recording supports paced replay measurements, and timing the receiver-to-host link requires a live measurement on that setup. [Current capture](REPRODUCING.md#november-30-real-iq-results)

| Segment | Approximate latency | Who controls it today |
|---|---|---|
| RF → USB transfer → SDR sample buffer | **10–60 ms**, set by USB transfer size (librtlsdr default 256 KB ≈ 55 ms at 2.4 MS/s) | librtlsdr defaults |
| Demodulation and output batching (dump1090/readsb) | **1–100+ ms**, depending on network flush settings | another process |
| Decode → state → publish (the code we would otherwise optimize) | **1–10 µs** | us |
| Database write and poll | **1,000–2,000 ms** | Fall 2025 design |

These estimates motivated the original sample-to-wire target. The [paced IQ measurement](REPRODUCING.md#iq-into-the-live-pipeline) covers the interval from the last sample of a frame to UDP submission. The [browser comparison](bench/results/legacy-baseline/README.md) estimates update times for the earlier UI. The current [Cesium viewer](bench/group05/README.md) receives track updates through the gateway.

---

## 2. Goals, Targets, and Non-Goals

### Goals
1. **Own the wire:** demodulate raw IQ samples in-house with a SIMD demodulator. readsb becomes a correctness oracle, outside the live path.
2. **Redundant A/B lines:** two independent radio chains, merged by a line arbiter, as exchange feed handlers do.
3. **A C++ hot path** with no allocation, no locks, and no syscalls beyond I/O, on pinned and isolated cores.
4. **A market-data-grade feed:** MoldUDP64-style sequenced multicast with retransmission and snapshots, defined overload behavior, and a conflated feed for slow consumers.
5. **Several transports, compared on the same histograms:** kernel UDP, io_uring, AF_XDP (kernel bypass), and a shared-memory broadcast ring.
6. **Hardware-timestamped measurement:** NIC timestamps and PTP for true one-way wire latency, cycle-level stage costs, and an explanation for every tail outlier class we observe.
7. **Correctness you can rely on:** TLA+-checked recovery protocol, memory-model-tested rings, deterministic simulation testing, fuzzing, and differential oracles.
8. **Generality:** the same infrastructure builds an order-by-order (L3) book from **Nasdaq ITCH 5.0** at exchange rates.

### Targets (initial, to be validated in Weeks 3–5)
| Metric | x86-64 Linux benchmark host | Raspberry Pi 5 |
|---|---|---|
| Demodulator cost | ≤ 10 cycles/sample (AVX2) | ≤ 30 cycles/sample (NEON) |
| Demodulator sensitivity | ≥ 90% of readsb's valid frames on the same IQ recording | same |
| **Sample-to-wire** (preamble sample → NIC TX timestamp) | p99 < 5 ms, versus ~50–150 ms through default readsb | p99 < 8 ms |
| Decode + state update, per frame | p99 < 300 ns | p99 < 2 µs |
| Frame ready → `sendmsg` returns (kernel UDP) | p99 < 10 µs | p99 < 40 µs |
| AF_XDP versus kernel UDP | ≥ 2× lower p99 TX latency | measured (copy mode only, see §9.3; on a veth pair copy mode equals kernel UDP) |
| Shared-memory IPC (same host) | p99 < 500 ns publish → consumer read | p99 < 2 µs |
| Pipeline throughput under replay | ≥ 2 M frames/s | ≥ 200 k frames/s |
| ITCH L3 book build (Workstream J) | ≥ 20 M msg/s per core (stretch: 50 M) | n/a |
| Frame → browser render | < 100 ms (versus about 2 s today) | same |

Reported as cycles where the work is CPU-bound and as ns or µs where it crosses a boundary.

### Non-goals
- DPDK on unsupported NICs. AF_XDP gives us kernel bypass on stock Linux, and we explain where DPDK or ef_vi would go further.
- Live trading of any kind. All exchange data is historical or public read-only. The backtester is paper only.
- Weather and visibility classification (cut from the earlier plan to protect depth).

---

## 3. Scope Priorities

The plan is deliberately prioritized so the core is finished to a high standard before breadth is added.

| Priority | Items |
|---|---|
| **Must** (core project) | A: SIMD demodulator · C: decoder · D: track state · E: multicast feed with gap recovery (kernel UDP) · F: overload semantics · G: record/replay/measurement with baselines |
| **Should** (makes it an HFT-grade systems project) | B: A/B arbitration · E: AF_XDP, hardware timestamps and PTP, shared-memory IPC · F: conflated feed · H: TLA+ and memory-model testing · I: noisy-neighbor isolation with minimal camera fusion |
| **Could** (planned, scheduled late) | J: ITCH 5.0 L3 book · E: io_uring transport · H: deterministic simulation testing |
| **Stretch** | Backtester with matching simulation · FPGA demodulator / ITCH parser · multilateration |

---

## 4. Target Architecture

```
  Antenna A ─▶ Receiver A ────▶ [IQ Ingest A]─SPSC─▶[Demod A]─┐
                                  core 1           core 2     │ SPSC
                                                              ▼
                                                         [Arbiter]─SPSC─▶[Decode+State]─SPSC─▶[Publish]──▶ transport
                                                           core 4           core 5             core 6       │
                                                              ▲ SPSC                                        │
  Antenna B ─▶ Receiver B ────▶ [IQ Ingest B]─SPSC─▶[Demod B]─┘                                             │
                                  core 3           core 3                                                   │
                                                                                                            │
  Off the live path:  readsb (oracle) · [Recorder] tap on IQ and frames · per-thread HDR histograms         │
                                                                                                            ▼
   ┌───────────── Transports (selected at startup, benchmarked against each other) ────────────────────────────┐
   │ kernel UDP multicast │ io_uring (SQPOLL) │ AF_XDP (XSK, own Eth/IP/UDP headers) │ /dev/shm broadcast ring │
   └──────────┬───────────────────────┬──────────────────────────────┬────────────────────────┬──────────────┘
              ▼                       ▼                              ▼                        ▼
       WebSocket gateway        Conflated feed (10 Hz)        Camera fusion            feed-cli / latency probe
       ─▶ browser map           ─▶ slow consumers             (noisy-neighbor test)    (HW RX timestamps)

   Gap recovery: Retransmit server (UDP unicast, last 65,536 msgs) + Snapshot server (TCP, full table "as of seq N")
```

Core numbers are for an x86 host with at least 8 isolated cores. On a 4-core Pi 5, the pipeline runs a single line (A only), with demodulation, decode, and state fused onto fewer cores. That layout is benchmarked separately.

**Design rules for the hot path**
- **One thread per stage, pinned** with `pthread_setaffinity_np` to cores isolated with `isolcpus=`, `nohz_full=`, and `rcu_nocbs=`. IRQs are steered away from those cores, and the CPU governor is set to `performance`.
- **Lock-free SPSC ring buffers** between stages. Capacity is a power of two. Head and tail sit on separate 64-byte cache lines. Each side keeps a cached copy of the other side's index. Ordering uses `acquire`/`release` only. Messages are fixed-size PODs copied by value.
- **No allocation after startup.** All memory is allocated on 2 MB huge pages where available, pre-faulted, and locked with `mlockall`. Debug builds abort if `malloc` is called on a hot thread.
- **Busy-spin consumers** with `pause` (x86) or `yield` (ARM). A backoff mode exists for fair comparison on small machines.
- **Event time, not wall time.** All state logic uses the frame's own timestamp, so replay is deterministic (§11.2).
- **Pluggable at both ends.** Sources (live SDR, IQ file, Beast TCP, frame recording, load generator, later FPGA) and transports are templated into the hot loop, so there are no virtual calls per message.

---

## 5. Workstream A — RF Ingest and SIMD Demodulator

### 5.1 IQ ingest
- **Supervisor's receiver:** the existing pipeline consumes exported SC16Q11 IQ through `adsb-live --iq`. To measure live acquisition latency and sample loss, first confirm the receiver's streaming interface and clock. The documented replay benchmark starts at the sample clock of a saved file. [Capture and replay details](REPRODUCING.md#november-30-real-iq-results)
- **RTL-SDR lab input:** `librtlsdr` calls `rtlsdr_read_async` on a reader thread. The callback copies each USB transfer into a pre-allocated IQ ring, stamps arrival using a monotonic clock, and tracks the sample index and application-side drops.
- **RTL-SDR USB transfer-size experiment:** sweep USB transfer sizes from 256 KiB (≈ 55 ms of `cu8` samples at 2.4 MS/s) to 16 KiB (≈ 3.4 ms) and buffer counts from 2 to 32. Compare latency, block drops and CPU load for this lab input.

### 5.2 Demodulator
- **Stage 1 (2.0 MS/s):** one sample per 0.5 µs chip, the classic dump1090 layout. This is the simplest correct design, and gets us to M1 quickly.
- **Stage 2 (2.4 MS/s):** the readsb-style demodulator with phase tracking for better sensitivity.
- **Magnitude:** compute `|I + jQ|` with SIMD (AVX2 / NEON) using an approximation such as alpha-max-plus-beta-min. Benchmark it against the classic 64K-entry, 128 KB lookup table, which does not fit in L1. Measure cache misses for both.
- **Preamble detection:** a vectorized correlation over the 8 µs, 4-pulse preamble pattern with relative-amplitude checks. Candidates go to a scalar bit slicer that reads 56 or 112 bits.
- **CRC-24** check, as in §7.2. Output is a `RawFrame` (payload, sample index, signal level, host timestamp of the containing block), the same struct the Beast parser produces. Everything downstream is source-agnostic.
- **Timing:** we own the sample counter. A frame's radio time is `block_host_time + (sample_index − block_start) / sample_rate`. The estimate relates sample indices to block arrival times. Benchmark reports identify the input clock and whether the timing starts at paced replay or a live sample source.

### 5.3 Verification and comparison
- **Differential against readsb** on the same IQ recordings (`--ifile`): per-frame match/miss/extra classification, sensitivity as a function of signal level, and false-decode rate.
- Fuzz the demodulator with noise-only and clipped IQ inputs. Invariant: it never emits a frame that fails CRC.
- **Beast TCP source retained:** readsb's Beast output on port 30005 stays as an alternative `FrameSource`. That lets the decoder (C) start before the demodulator is finished, and gives a "readsb in the path" baseline.

---

## 6. Workstream B — A/B Line Arbitration

Exchanges publish every message on two redundant feeds (A and B). Feed handlers take whichever copy arrives first and use the other only to fill gaps. ADS-B fits this naturally if we run **two independent radio chains at the same site**.

### 6.1 Setup
- Two independent 1090 MHz receive chains with separate antennas and capture paths, so they tolerate different losses and interference. Two inputs on one SDR can support channel comparison, while A/B resilience needs independent chains.
- Each line runs its own ingest and demodulator threads into its own SPSC ring to the arbiter.

### 6.2 Arbitration
- ADS-B has **no sequence numbers**, so frame identity is **the payload itself** (56 or 112 bits) within a short host-time window.
- The arbiter keeps a small open-addressing table of `(payload hash → first-seen time, line)` entries with a **5 ms** window. That is far below the minimum spacing of legitimately repeated identical payloads (≥ ~400 ms for position and identity messages), so a real repeat is never discarded.
- The first arrival is forwarded and the second is dropped and counted. There is no waiting on the slower line: arbitration adds only a table lookup to the fast line's latency.

### 6.3 Measurements
- **Unique-frame contribution of each line:** frames only A received, only B received, and both.
- **Win rate and win margin:** the distribution of `t_late − t_early` for frames received on both lines. This is the latency saved by arbitration.
- **Relative clock behavior of the two dongles:** at the same site, the true arrival-time difference is about 0. Comparing the two sample counters directly measures their crystal offset and drift, which is the groundwork for multilateration (§15.4).
- Fault injection: unplug, detune, or attenuate one line, and show that the output feed has no gap.

### 6.4 Status (built, on simulated lines)
- `Arbiter` (`core/include/adsb/ingest/arbiter.hpp`): payload + length as identity, FIFO of entries with an open-addressing index, event-time window, up to four lines, the §6.3 counters, win-margin histograms, and a linear fit of the two radio clocks. In `adsb-live` the state thread merges two ingest queues (two readsb Beast streams, or two IQ inputs through our demodulator) by receive time; `adsb-replay --arbitrate` repeats a live run's decisions from its recording.
- The window had to grow beyond 5 ms in `adsb-live`: readsb batches its Beast output for up to 50 ms, and an IQ line hands over a whole block's frames at once (6.8 ms at 16,384 samples), so copies arrive further apart than the radio path alone would suggest. Defaults: 60 ms for Beast lines, twice the block duration for IQ lines.
- Fault injection is simulated (`adsb-synth --outage`, a Beast server stopped mid-run). A real input-failure test needs two independent receive chains. Results: `core/README.md`, *A/B line arbitration*.

---

## 7. Workstream C — Mode S Decoder

### 7.1 Scope
| Downlink Format | Content | CRC handling |
|---|---|---|
| **DF17** | ADS-B Extended Squitter (main target) | Parity must be 0. ICAO address is in the clear. |
| **DF18** | TIS-B / ADS-R / non-transponder | Parity must be 0 |
| **DF11** | All-call reply | Parity XOR interrogator ID; accept IID 0 only |
| DF4/5/20/21 | Surveillance altitude/identity | Recover ICAO from the CRC residual; accept **only if the ICAO is already a live track** |

DF17 type codes decoded:
| TC | Message | Fields |
|---|---|---|
| 1–4 | Identification | Callsign (6-bit charset, 8 chars), emitter category |
| 5–8 | Surface position | Surface CPR (local decode against receiver position), ground speed, track |
| 9–18 | Airborne position (baro altitude) | CPR lat/lon, 12-bit altitude (Q-bit 25 ft or Gillham 100 ft) |
| 19 | Airborne velocity | Subtypes 1/2 (ground speed) and 3/4 (airspeed and heading), vertical rate |
| 20–22 | Airborne position (GNSS height) | As above, with geometric altitude |
| 28 / 29 / 31 | Status, target state, operational status | Squawk/emergency, selected altitude, NIC/NAC/SIL |

### 7.2 Implementation details
- **CRC-24** (generator `0xFFF409`): a 256-entry, 1 KB table, so it stays in L1. Slice-by-4 and a carry-less-multiply (PCLMULQDQ / PMULL) variant are benchmarked. Single-bit error correction is off by default, and its effect on false decodes is measured.
- **Bit extraction:** load the 112-bit message into two `uint64_t` registers and extract fields with constant shifts and masks.
- **CPR decoding:**
  - **Global decode** needs an even/odd pair from the same aircraft within 10 s (event time). The NL lookup is a precomputed 59-entry threshold table, so no trigonometry runs on the hot path.
  - **Local decode** against the last known position, or the receiver position.
  - **Reasonableness check:** reject a position if the implied speed is above Mach 1 or the jump exceeds 180 NM. Rejections are counted.
- **Output:** a fixed-size `DecodedMsg` POD. No strings anywhere.

### 7.3 Verification
1. Known vectors from *The 1090 MHz Riddle* (J. Sun) and the **pyModeS** test suite.
2. **Differential oracle:** the same recording is decoded by readsb (fed through its Beast input on port 30004) and by our decoder. Fields are diffed per frame. **pyModeS** is a second oracle.
3. **libFuzzer** with ASan and UBSan, seeded with real frames.
4. Property tests: CPR and altitude encode → decode round trips across the full input range.

---

## 8. Workstream D — Track State Engine

### 8.1 Data structure
- An **open-addressing hash table** keyed by 24-bit ICAO. Capacity is a power of two (default 8,192). It uses linear probing, a Fibonacci hash, and backward-shift deletion (no tombstones).
- **A cache-conscious split:** an index array of `icao` and `slot` (8 B per entry, 8 per cache line), a **64-byte cache-line-aligned hot record** (position, altitude, velocity, timestamps, update bitmask), and a cold record (callsign, squawk, quality, CPR buffers, counters).
- **Baselines:** `std::unordered_map<uint32_t, Track>` and `absl::flat_hash_map`.

### 8.2 Semantics
| Concern | Rule |
|---|---|
| **Duplicates** | Removed across lines by the arbiter (§6). Within a single line, a per-track ring of `(payload hash, time)` catches demodulator double-detections. |
| **Out-of-order frames** | Each field group keeps its own event timestamp. Older updates are dropped and counted. |
| **Stale-track expiry** | A **timing wheel** (1 s buckets, 64 s horizon) driven by event time. A track is evicted after 60 s of silence and a `TrackDelete` is published. |
| **Change detection** | A `TrackUpdate` is published only when a field actually changes. The bitmask tells subscribers which fields changed. |

### 8.3 Benchmarks
- Google Benchmark: lookup hit, lookup miss, insert, and update at 100 / 1k / 10k tracks, with uniform and Zipf-skewed key distributions. Reported as ns/op, cycles/op, and cache misses/op.
- End-to-end state-stage histograms under replay at 1×, 100×, and max speed, against both baselines.

---

## 9. Workstream E — Feed Distribution and Transports

### 9.1 Framing: modeled on Nasdaq MoldUDP64
**Packet header (20 bytes):** `session` char[10] (changes on every publisher restart), `seq` u64 (sequence number of the first message), `count` u16 (`0` = heartbeat, `0xFFFF` = end of session). It is followed by `count` message blocks, each prefixed with a `u16` length.

Byte order: **little-endian for our own ADS-B messages**, a deliberate deviation recorded in the spec. **ITCH payloads (§14) are carried unchanged in their native big-endian form**, because MoldUDP64 is ITCH's real transport, so the framing layer is shared exactly.

**`TrackUpdate` (64 bytes, fixed). Draft layout** (superseded: feed v1 is 72 bytes, with heading, airspeed, `nic` and `adsb_version`; the current table is in `protocol/feed_spec.md` §3):
| Offset | Field | Type | Unit |
|---|---|---|---|
| 0 | `msg_type` | u8 | `'U'` |
| 1 | `version` | u8 | 1 |
| 2 | `update_mask` | u16 | which fields changed |
| 4 | `icao` | u32 | lower 24 bits |
| 8 | `event_ts_ns` | u64 | radio time of the frame (§5.2) |
| 16 | `sample_index` | u64 | per-line sample counter, with the line ID in the top 4 bits |
| 24 | `lat_e7` / `lon_e7` | i32 ×2 | 1e-7 deg |
| 32 | `alt_ft` | i32 | ft |
| 36 | `gs_dkt` | u16 | 0.1 kt |
| 38 | `track_cdeg` | u16 | 0.01 deg |
| 40 | `vrate_fpm` | i16 | ft/min |
| 42 | `squawk` | u16 | BCD |
| 44 | `callsign` | char[8] | space-padded |
| 52 | `category`, `nic`, `flags` | u8 ×3 | `flags` includes baro/GNSS altitude and winning line |
| 55 | reserved | u8 | |
| 56 | `publish_ts_ns` | u64 | software timestamp taken just before transmit |

Other message types: `TrackDelete` (16 B), `FusionMatch` / `UnidentifiedObject` (fusion), and ITCH messages (unchanged). The spec lives in `protocol/feed_spec.md`. **C++, JavaScript, and Python struct definitions are generated from one schema file**, and CI checks a golden packet across all three.

### 9.2 Publishing policy
- A packet holds 20 + 22 × (2 + 64) = **1,472 bytes**, which fits a 1500-byte MTU with no fragmentation.
- Flush policy is part of the benchmark: `immediate` versus `batch` (flush when full or after N µs). We plot the latency/throughput tradeoff.
- `IP_MULTICAST_TTL=1`, **wired Ethernet only**. Wi-Fi multicast is rate-limited and lossy.

### 9.3 Transports (selected at startup, compared on identical histograms)
| Transport | Implementation notes |
|---|---|
| **Kernel UDP** | `sendmsg`/`recvmmsg` with `SO_BUSY_POLL`. This is the baseline. |
| **io_uring** | `IORING_SETUP_SQPOLL`, so a kernel thread polls submissions and no syscall is made per packet. Registered socket; a fixed buffer pool (registered buffers only pay off for zero-copy sends, which cost more than a copy for datagrams this small). Built: `--transport uring`, see `core/README.md`. |
| **AF_XDP** | Publisher: an XSK socket in TX mode, building Ethernet, IPv4, and UDP headers ourselves (multicast MAC `01:00:5e` plus the low 23 bits of the group address). Subscriber: a small XDP/eBPF program redirects our UDP port into the XSK map and passes everything else to the kernel. **Zero-copy needs driver support** (Intel `igc` / `i40e` / `ice`, Mellanox `mlx5`). The Pi 5's NIC runs in copy mode only, and we report both. Built, both sides: publisher `--transport xdp`, raw `<linux/if_xdp.h>`, copy/zero-copy/auto, copy mode over veth equal to kernel UDP; subscriber `--rx xdp`, the redirect program as eBPF instructions loaded with `bpf()` and attached through a BPF link, send → receive p50 1.13 µs against 1.71 µs through the kernel socket (veth, copy mode). See `core/README.md`. |
| **Shared-memory broadcast ring** | For subscribers on the same host: a single-producer, multi-consumer log on `/dev/shm` backed by huge pages (Aeron / LMAX Disruptor style). Each consumer keeps its own cursor. A consumer that falls a full lap behind detects it from the sequence number and recovers from a snapshot. |

### 9.4 Hardware timestamps and clock sync
- `SO_TIMESTAMPING` with `SOF_TIMESTAMPING_TX_HARDWARE` and `RX_HARDWARE` on publisher and subscriber NICs. Check support with `ethtool -T`.
- **linuxptp:** `ptp4l` syncs the NIC clocks between hosts, and `phc2sys` syncs each NIC clock to its system clock. We report the PTP offset alongside every cross-host result.
- That splits each packet's journey into measured segments: **software → NIC TX** (stack latency), **TX → RX** (wire plus switch, or direct cable), and **NIC RX → application** (receive path).

### 9.5 Gap detection and recovery
1. On `seq > expected_seq`, the subscriber buffers what arrived and sends a unicast **retransmit request** to the retransmit server, which holds a ring of the last 65,536 messages (about 4 MB).
2. If the gap is older than that ring, the subscriber falls back to the **snapshot server** (TCP): full table "as of seq N", then the buffered messages with `seq > N`.
3. Heartbeats every 1 s, so a subscriber detects a gap even when traffic stops.
4. Fault injection (`--drop-rate`, `--drop-burst`, `tc netem`). The test asserts that the reconstructed table is **byte-identical** to the publisher's.

### 9.6 Subscribers
| Subscriber | Language | Purpose |
|---|---|---|
| `feed-cli` | C++ | Sequence verification and latency probe (software and hardware RX timestamps) |
| **WebSocket gateway** | Node (`dgram` multicast) | Pushes binary frames to the existing Leaflet/Cesium UI, **replacing the 2 s database polling**. Subscribes to the conflated feed. |
| Camera fusion | Python | §13 |
| Archiver (optional) | Python | Keeps the existing Postgres history, statistics, and trails working |

---

## 10. Workstream F — Overload Semantics and Conflation

A feed handler is judged by what it does when it cannot keep up, not only by how fast it is when it can.

### 10.1 Overload policy at each boundary
| Boundary | Policy | Reason |
|---|---|---|
| SDR → IQ ring | **Drop the sample block** and count it | The radio cannot be paused. Loss is recorded at the single place it can occur. |
| IQ ring → demodulator → arbiter → decode/state → publish | **Producer spins** (lossless inside the pipeline) | Internal stages stay lossless, so pressure shows up at the SDR boundary as counted drops. |
| Publisher → network | **Never block**. A socket-buffer or XSK ring overflow is counted. | Subscribers recover through gap recovery. |
| Shared-memory ring → consumer | **Producer never waits**. A lapped consumer resyncs from a snapshot. | A slow consumer must never slow the producer. |

### 10.2 Conflated feed
- A separate multicast group carrying **only the latest state per aircraft** at a configurable rate (default 10 Hz). It is built from a per-ICAO dirty bitmap, so the cost is proportional to the number of changed aircraft, not total aircraft.
- The browser gateway and camera fusion subscribe here, as real vendors do with slow consumers.

### 10.3 Measurements
- Run the load generator at 1×, 2×, and 10× the measured saturation rate. Report where loss occurs, how much, how quickly the system recovers, and how latency degrades. Healthy degradation means a bounded queue delay and loss counted only at the SDR boundary, with no crash and no unbounded memory.

---

## 11. Workstream G — Record, Replay, and Measurement

### 11.1 Recording formats

- The proposed `.iqrec` format was superseded by [raw IQ and SigMF](bench/iq-gui/README.md). At 2.4 MS/s, each Pluto+ SC16Q11 channel uses 9.6 MB/s. The RTL-SDR cu8 stream uses 4.8 MB/s.
- [`.adsbrec` version 2](core/include/adsb/record/recording.hpp) stores received frames, event and radio timestamps, receiver line, type, signal and repair flags. The reader also accepts version 1 files. The footer contains a record count and CRC-32.

### 11.2 Deterministic replay
- Speeds: `1×`, `N×`, `max`.
- **Determinism contract:** for a given recording and build, the published message stream, excluding wall-clock timestamp fields, is **byte-identical** across runs and speeds. CI compares a SHA-256 of the stream against a golden hash.

### 11.3 Measurement harness
- **Timestamp points:** first preamble sample (radio time) → frame demodulated → arbitrated → decoded → state updated → transmitted (software) → **NIC TX (hardware)** → **subscriber NIC RX (hardware)** → subscriber application.
- **Histograms:** per-thread, fixed-memory, log-linear (HdrHistogram-style, 1 ns to 10 s), merged after the run. Reported: p50, p90, p99, p99.9, p99.99, max, and throughput. CPU-bound stages are also reported in **cycles** using `rdtsc` / `CNTVCT_EL0` and `perf stat` counters.
- **Coordinated omission:** latency is measured from the **intended** send time during fixed-rate replay.
- **Methodology:** warmup, ≥ 5 runs per configuration, pinned frequency, isolated cores, and host configuration recorded in every result file (`bench/results/*.json`).

### 11.4 Synthetic load generator
- Multiplies traffic from a recording by remapping ICAOs (recomputing CRC) and offsetting positions: **10,000+ aircraft**, up to millions of frames per second.
- Injects pathological cases: duplicate bursts, reordered frames, corrupt CRCs, and split CPR pairs.
- Also generates **synthetic IQ**: frames modulated into noise at a chosen signal-to-noise ratio, for demodulator sensitivity curves with known ground truth.

### 11.5 Baselines: before versus after
| Comparison | "Before" | "After" |
|---|---|---|
| **System level** | Fall 2025: dump1090 → SBS-1 → Python → Postgres → 2 s poll | IQ → own demodulator → A/B → C++ → multicast → WebSocket |
| **Radio path** | readsb in the path, default buffers | Own demodulator and measured buffering on the receiver's actual interface |
| **Implementation level** (same code, chosen by a build flag) | Mutex and condition-variable queues, `unordered_map`, `std::string`, heap allocation per message, unpinned threads | SPSC rings, open addressing, POD messages, no allocation, pinned and isolated cores |
| **Transport** | Kernel UDP | io_uring, AF_XDP, shared memory |
| **Ablation** | Each optimization turned off one at a time | Shows which change bought the improvement |

### 11.6 Tail analysis
Every p99.9 and max value is explained, not just reported. Tools: `perf record` / `perf stat`, `perf sched`, `ftrace`, `bpftrace` (scheduler and IRQ events lined up against outlier timestamps), and `/proc/interrupts`. Candidate causes, tested one at a time: page faults, IRQs, frequency transitions, SMT siblings, timer ticks, USB callback jitter, hash table probe-length spikes, and last-level-cache contention (§13).

---

## 12. Workstream H — Correctness and Verification

| Technique | Applied to | What it proves |
|---|---|---|
| **TLA+ model plus TLC model checking** | Sequenced feed, retransmit, snapshot, and session restart, under loss, duplication, and reordering | Safety: every message is applied exactly once, in sequence order. Liveness: a subscriber that keeps receiving packets eventually matches the publisher's state. Checked within bounded model sizes. |
| **Memory-model testing** | SPSC ring and shared-memory broadcast ring | ThreadSanitizer, multi-hour stress runs on **ARM** (the Pi 5, where weak memory ordering exposes bugs x86 hides) and on x86, plus **GenMC** model checking of the ring core written with C11 atomics |
| **Deterministic simulation testing** | Publisher, retransmit/snapshot servers, and subscribers in one process, with simulated network and clock | Millions of seeded fault schedules in nightly CI. Any failure replays exactly from its seed. Built: `adsb-dst` (`core/include/adsb/feed/dst.hpp`), CI jobs `dst` and `dst-nightly`. |
| **Fuzzing** (libFuzzer + ASan/UBSan) | Beast parser, Mode S decoder, demodulator, ITCH parser | No crashes, no out-of-bounds reads, no invalid frames emitted |
| **Differential oracles** | Demodulator against readsb (IQ), decoder against readsb and pyModeS, ITCH book against a reference implementation (§14) | Agreement within documented tolerances |
| **Determinism hash** | Full pipeline replay | Byte-identical output across runs |

---

## 13. Workstream I — Noisy Neighbor and Camera Fusion

Camera fusion is kept, but its main purpose is now a systems experiment. **Colocated workloads compete with the pipeline for cores, cache, and memory bandwidth**, which is a real production concern for trading servers. The fusion process is a realistic noisy neighbor: CPU-heavy, cache-thrashing, and bursty.

### 13.1 Interference experiment
Run fusion inference, plus `stress-ng` memory workers as a controlled second neighbor, **on the same host** as the pipeline, and measure the pipeline's histograms in each configuration:

| Configuration | Expected effect |
|---|---|
| Pipeline alone | Baseline |
| + neighbor, no isolation | Tail latency grows from preemption and cache contention |
| + core isolation (`isolcpus`, `nohz_full`) | Removes preemption. Last-level-cache contention remains. |
| + **Cache Allocation Technology** (`resctrl` L3 partition) | Removes most last-level-cache contention |
| + **Memory Bandwidth Allocation** | Limits the neighbor's DRAM bandwidth |
| + IRQ affinity | Removes interrupt noise on the pipeline cores |

This requires Intel RDT or AMD PQoS (check `/sys/fs/resctrl` and the `cat_l3` / `rdt_a` CPU flags). If the benchmark host lacks it, we report core isolation results and document the gap.

### 13.2 Minimal fusion pipeline
1. **Camera:** a Pi HQ Camera or a USB camera with telephoto lens, pointed at the **CMI approach path**, where aircraft are large enough in the image.
2. **Timing:** sensor timestamps from libcamera / V4L2. chrony on every host, with offset logged.
3. **Extrapolation:** a constant-velocity Kalman filter in ENU coordinates (a port of [kalman-filter.js](archive/fall-2025/ads/kalman-filter.js)) predicts each track's position at the exact frame time, consuming the **conflated feed**.
4. **Projection:** geodetic → ECEF → ENU → camera frame → pixel, with the covariance projected to a pixel uncertainty ellipse. Intrinsics come from a checkerboard. Extrinsics come from `solvePnP` using matched ADS-B aircraft as calibration targets.
5. **ROI detection:** run only inside each track's 3σ ellipse, plus a **1 Hz full-frame scan** to find aircraft that are not broadcasting.
6. **Matching:** Hungarian assignment on Mahalanobis distance with χ² gating. A detection unmatched for N frames is published as `UnidentifiedObject` and highlighted in the GUI.

### 13.3 Measurements
Inference latency with ROI versus full frame, projection error, match rate, and clock offset. The interference matrix from §13.1 is the main result.

---

## 14. Workstream J — Exchange Data: Nasdaq ITCH 5.0 L3 Book

This proves the infrastructure is market-data infrastructure, not ADS-B-only code, using a real exchange's binary protocol at real exchange rates.

### 14.1 Data
- **Nasdaq TotalView-ITCH 5.0** historical sample files, published by Nasdaq. Each is a full trading day of order-by-order messages, several GB compressed and hundreds of millions of messages.
- Message types: system event, stock directory, **Add Order (`A`, `F`)**, **Order Executed (`E`, `C`)**, **Cancel (`X`)**, **Delete (`D`)**, **Replace (`U`)**, Trade (`P`), and others.

### 14.2 Pipeline reuse
- File source → **MoldUDP64 replay over our own multicast and transports** (ITCH's native transport) → subscriber-side ITCH parser → **L3 book builder** → top-of-book updates published as a feed.
- The same SPSC rings, histograms, replay modes, fault injection, gap recovery, and load generator are used unchanged.

### 14.3 Book design
- **Order store:** order reference numbers are dense and increasing over a day, so orders live in a **direct-indexed array** or flat table keyed by reference number, avoiding a general hash map.
- **Price levels:** for each symbol, arrays indexed by price tick around a moving center, with a sorted fallback for far-from-market prices. Best bid and ask are tracked incrementally.
- **Symbols:** locate codes map directly to per-symbol book slots, with no string handling on the hot path.

### 14.4 Validation and targets
- Invariants: no negative quantities, every execute/cancel/delete refers to a live order, books never cross outside auction periods, and the book matches a reference implementation's top-of-book at sampled timestamps.
- **Throughput target:** ≥ 20 M msg/s per core on a full-day file (stretch: 50 M), with per-message-type cycle costs and end-to-end histograms through the multicast stack.

---

## 15. Stretch Goals

Each stretch goal is planned to build on the core rather than start from scratch.

### 15.1 Backtester with matching simulation
- An event-driven strategy API (`on_book_update`, `on_trade`, `on_timer`), identical in replay and live paper mode.
- A **price-time priority matching simulation** using the **queue position** estimated from the L3 book, with configurable feed latency and order latency distributions.
- Main output: **PnL against latency** for a simple strategy, the curve that justifies the rest of the project. **Paper only.**

### 15.2 FPGA
- **Demodulator:** preamble detector, PPM bit slicer, and streaming CRC-24 in SystemVerilog, emitting the same `RawFrame` format. Verified in **Verilator** against `.iqrec` files, diffed against our software demodulator and readsb.
- **ITCH parser and top-of-book:** the classic FPGA market data design, verified against our software book.
- Deployed to a board if one is available. Measured in clock cycles per message against the software paths.

### 15.3 Hardware SDR alternative
- If a higher-end SDR with an FPGA (for example a USRP-class or LimeSDR-class device) is available, compare it against the RTL-SDR on sample-to-wire latency and sensitivity.

### 15.4 Multilateration
- **Needs:** ≥ 3 stations (≥ 4 for 3D without barometric altitude), several km apart, with overlapping coverage.
- **Clock sync** builds on the dongle drift characterization from A/B (§6.3). **Reference aircraft** that broadcast their own ADS-B positions let us solve continuously for each station's clock offset and drift.
- **Solver:** TDOA equations by Gauss-Newton or Levenberg-Marquardt. Validated against ADS-B-equipped aircraft's own positions. The 2.4 MS/s sample period (≈ 417 ns, about 125 m) is the raw resolution; sub-sample interpolation of the preamble improves on it.

---

## 16. Repository Layout

The original plan also proposed exchange, backtesting and FPGA projects.
The current checkout contains the following parts of the ADS-B project.

| Path | Purpose |
|---|---|
| [README.md](README.md) and [REPORT.md](REPORT.md) | Final report draft and earlier engineering notes |
| [core/](core/README.md) | C++20 generator, demodulator, tracking, feed and replay tools |
| [protocol/](protocol/feed_spec.md) and [spec/](spec/README.md) | Feed v1 schema, generated messages and verification models |
| [gateway/](gateway/README.md) | Live and replayed tracks over WebSocket |
| [bench/group05/](bench/group05/README.md) and [bench/iq-gui/](bench/iq-gui/README.md) | Dashboard adapter, replay controls and IQ Workbench |
| [bench/coherent/](bench/coherent/README.md), [bench/matlab/](bench/matlab/README.md) and [bench/crosscheck/](bench/crosscheck/README.md) | Paired IQ studies, waveforms and decoder comparisons |
| [bench/lab/](bench/lab/README.md) and [bench/results/](bench/results/) | Benchmark scripts and published measurements |
| [data/](data/) | Lookup data and the [on-demand Box IQ workflow](data/BOX_IQ_PULL.md#on-demand-box-iq-downloads) |
| [archive/fall-2025/](archive/fall-2025/README.md), [ads-b-receiver/](ads-b-receiver/README.md) and [data-generator/](data-generator/README.md) | Retired web app, streamer and mock data service |

---

## 17. Toolchain and Dependencies

The table records the original toolchain plan. For a current build, follow
[setup](SETUP.md#2-install-prerequisites) and the [test instructions](REPRODUCING.md#build-and-test-suites).

| Area | Choice |
|---|---|
| Language | C++20 (GCC ≥ 12 / Clang ≥ 15), `-O3 -march=native`, LTO, **profile-guided optimization** for benchmark builds |
| Build | [CMake presets](core/CMakePresets.json) include `debug`, `asan`, `tsan`, `release`, `bench`, `naive-baseline`, `fuzz` and `fuzz-standalone`. Ninja is optional. |
| SDR | librtlsdr; readsb (oracle and baseline) |
| Kernel interfaces | liburing; AF_XDP and eBPF through raw syscalls (`<linux/if_xdp.h>`, `bpf()`), no libxdp / libbpf; `SO_TIMESTAMPING`, `resctrl` |
| Time sync | linuxptp (`ptp4l`, `phc2sys`), chrony |
| Testing | GoogleTest, Google Benchmark, libFuzzer, ASan, UBSan, TSan |
| Formal methods | TLA+ with TLC; GenMC |
| Reference libraries | Abseil `flat_hash_map` (benchmark baseline only), pyModeS |
| Fusion | Python 3.11, OpenCV, NumPy, ONNX Runtime |
| Profiling | `perf`, `ftrace`, `bpftrace` |
| CI | GitHub Actions runs [core checks](.github/workflows/core.yml), [analytics and dashboard tests](.github/workflows/analytics.yml) and [nightly simulations](.github/workflows/dst-nightly.yml). |

Timing measurements identify their host. Keep [M2 replay measurements](REPRODUCING.md#iq-into-the-live-pipeline) separate from [Linux Xeon benchmarks](bench/results/2026-12-20-xeon.md).

---

## 18. Hardware and Test Environments

The environments below were proposed for the original benchmarks.
The [project receiver](SETUP.md#receiver-data) supplied the Pluto+ recordings.
The [lab guide](bench/lab/README.md) describes the checks for a benchmark host.

| Environment | Hardware | Used for |
|---|---|---|
| **Receiver site** | Supervisor's ADS-B receiver, its live output, and a second independent 1090 MHz receive chain for A/B | Live ingest and A/B capture |
| **Benchmark host** | x86-64 Linux, ≥ 8 physical cores, **Intel RDT or AMD PQoS**, SMT off for benchmark runs | Headline numbers, noisy-neighbor and transport experiments |
| **NICs** | **2× NIC with hardware timestamping and AF_XDP zero-copy** (for example Intel i210/i225/i226, X710, E810), direct cable between hosts | Wire latency, PTP, kernel bypass |
| **Second host** | Any Linux box with a matching NIC | Cross-host subscriber |
| **Raspberry Pi 5** | 4 cores, RTL-SDR | ARM results, weak-memory-ordering testing, field demo |
| **Camera node** | Pi HQ Camera or USB camera + telephoto | Fusion |
| **Stretch** | FPGA board; extra receiver kits for MLAT | §15 |

[`check-host.sh`](core/scripts/check-host.sh) reports Linux host capabilities.
[`tune-host.sh`](core/scripts/tune-host.sh) previews runtime changes by default and prints boot-time recommendations.

---

## 19. Timeline and Milestones

The plan assumes a 14-week semester. The Beast TCP source lets the decoder and state work start before the demodulator is finished.

| Week | Milestone | Exit criteria |
|---|---|---|
| 1–2 | **M0 — Foundations** | CMake and CI working. SPSC ring, clock, and histogram done with tests. Hardware capability checks (`ethtool -T`, AF_XDP zero-copy, RDT). First IQ and frame recordings. Feed spec v1. |
| 2–5 | **M1 — Demodulator + decoder** (in parallel) | Demodulator at 2.0 MS/s reaching ≥ 90% of readsb on IQ recordings. Characterize capture buffering on the actual receiver interface. Decoder ≥ 99.9% agreement with the oracle. Fuzzers in CI. |
| 4–6 | **M2 — Track state + A/B arbitration** | Open-addressing table with expiry. Microbenchmarks against both baselines. Two-line arbitration live, with per-line contribution and win-margin results. |
| 5–7 | **M3 — Feed (kernel UDP)** | Publisher, retransmit and snapshot servers, `feed-cli`, gateway. The web UI runs off the feed. **TLA+ model checks.** Gap recovery passes under random and burst loss. |
| 7–9 | **M4 — Measurement + overload** | Determinism hash in CI. Load generator at 10k aircraft. Naive baseline. Overload tests at 2× and 10×. Conflated feed. **First full benchmark report.** |
| 8–11 | **M5 — Transports and isolation** | AF_XDP, shared-memory ring, and hardware timestamps with PTP across two hosts. Noisy-neighbor matrix with CAT/MBA. Minimal fusion live (from week 6 in parallel). |
| 10–12 | **M6 — ITCH L3 book** | Full-day ITCH file replayed through our MoldUDP64 stack. Book invariants pass. Throughput and per-message costs published. io_uring transport if time allows. |
| 12–13 | **M7 — Tuning and tail analysis** | PGO and ablation table done. Every p99.9 outlier class explained. Targets in §2 met or the gap explained. Deterministic simulation testing in nightly CI. |
| 13–14 | **M8 — Final** | Final report, demo video, reproducible benchmark instructions. Stretch goals only if M0–M7 are complete. |

**Suggested ownership** for a team of four: (1) RF ingest, demodulator, and A/B arbitration; (2) decoder, track state, and ITCH book; (3) feed, transports, PTP, and TLA+; (4) measurement, overload, noisy neighbor, and fusion.

---

## 20. Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| The in-house demodulator is less sensitive than readsb | Fewer frames | Start at 2.0 MS/s for correctness, then move to 2.4 MS/s. readsb's Beast source stays available. Report sensitivity honestly. |
| Small blocks raise scheduling overhead and can cause sample drops | Latency gain costs data | Measure latency and sample loss together for the receiver's transport |
| Benchmark NIC lacks hardware timestamps or AF_XDP zero-copy | Weaker transport results | Check in week 1. Buy a cheap Intel i210/i226 card if needed. Copy-mode AF_XDP is still reported. |
| Benchmark CPU lacks RDT | No CAT/MBA rows | Check in week 1. Report the isolation-only rows otherwise. |
| Live ADS-B traffic is too low to stress the pipeline | Weak throughput story | Synthetic load generator, plus the ITCH workstream for real exchange-rate data. |
| Scope is large | Breadth over depth | Strict Must/Should/Could tiers (§3). Must items finish to report quality before Should items start. |
| Wi-Fi multicast is unreliable | Spurious gaps | Wired Ethernet only. |
| Formal methods take longer than expected | Late M3 | Keep the TLA+ model to the protocol core (sequence, retransmit, snapshot). Session restart is optional. |

---

## 21. Open Decisions

These are team and hardware questions to settle in Week 1:

1. **Workstream owners** (see the suggestion in §19).
2. **Benchmark host:** which x86 Linux machine with root, ≥ 8 cores, and RDT?
3. **NICs:** do our hosts have hardware timestamping and AF_XDP zero-copy, or do we buy Intel i210/i226 cards?
4. **Second independent receiver and antenna** for the B line: purchase or borrow?
5. **Camera hardware and a site** with a view of the CMI approach path.
6. **FPGA board availability** through the course.
7. **ITCH data:** confirm access to and storage for full-day Nasdaq sample files.
8. **Large recordings:** Git LFS or external storage?

---

## 22. Professor Feedback and Progress (November 2026)

This section retains the original anchors. The [professor feedback tracker](PROFESSOR_FEEDBACK.md) now carries the December updates, evidence and follow-up tests.

### 22.1 What Prof. Lariviere asked for

Build a useful ADS-B fleet waveform generator for SDR testing, compare with MathWorks offerings, model motion, Doppler and distorted propagation, and study 1090 MHz transmitter stability by aircraft type. The [tracker](PROFESSOR_FEEDBACK.md) adds the subsequent priorities for recoverability, phase-coherent receivers, track-aided detection, and the Spring 2025 UI.

### 22.2 Progress so far

The C++ generator and decoder run on synthetic and recorded IQ, and the MATLAB adapter gives a second view of candidate detection and timestamp accuracy. The November 30 readsb comparison matched 95.82% overall and 98.42% of DF17. The [December 9 batch](bench/coherent/DEC09_BATCH.md) measured coverage across 25 recording pairs. MATLAB reproduced all 62 additions from the [December 14 beamforming replay](bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows) on the combined samples. One of those replies also decoded on an individual channel in MATLAB. Absolute bearing and the [camera identification](bench/coherent/SKYLINE.md) still need independent validation. [Results and commands](REPRODUCING.md)

### 22.3 What MATLAB offers

MathWorks provides a Communications Toolbox ADS-B receiver and a SoC Blockset packet transceiver. Use the former as a comparison receiver and the latter as a waveform-generation reference. The C++ generator supplies reproducible multi-aircraft distortion scenarios. The professor highlighted Phased Array System Toolbox for array simulations and beamforming. [MATLAB harness](bench/matlab/README.md) · [Toolbox shortlist](PROFESSOR_FEEDBACK.md#matlab-rf-tools-from-the-screenshot)

### 22.4 IQ scenario generator (Workstream A)

**Owner** · Role 1. Ryan built `adsb-iqsynth` and the [IQ model](core/include/adsb/sim/iq.hpp). The MATLAB comparison covers DF17 on synthetic IQ, including weak signals, multipath, refraction settings and a Doppler-off control. The C++ generator also supports optional Mode A/C replies from simulated rotating SSR radars. The next step is fitting the fleet and propagation model to held-out capture data.

**Scenario.** Reuse `adsb-synth`'s traffic and ground truth. Each aircraft has a position, altitude, velocity, transmit power class, and its own transmitter frequency model. The receiver has a location, an antenna pattern, and a model of its own impairments.

**Signal chain per transmission:**

| Effect | Model |
|---|---|
| Waveform | Mode S pulse-position modulation: 8 µs preamble, 56 or 112 bits of 1 µs, from the frames `adsb-synth` already encodes; optionally Mode A/C replies (framing pulses 20.3 µs apart, 12 code pulses 1.45 µs apart, SPI) |
| Geometry | Free-space path loss, propagation delay, elevation-dependent receive gain, and optional top- or belly-mounted aircraft antennas with fuselage shadowing |
| **Doppler** | Shift from the radial velocity: up to about ±0.9 kHz at 250 m/s and ±1.1 kHz at 300 m/s, changing as an aircraft passes the receiver |
| Transmitter frequency | Per-aircraft offset within the ±1 MHz tolerance, plus drift and jitter models (this feeds §22.5) |
| Multipath | Two-ray ground reflection (delay and strength from the geometry) plus optional fixed reflectors such as buildings |
| Atmosphere | Effective-Earth refraction controls the radio horizon and diffraction loss. Larger k-factors approximate anomalous propagation. Detailed weather-dependent loss is outside the current model. |
| Terrain | Optional local elevation grid for single-edge diffraction on the direct path and the legs to fixed reflectors. See the [flat-versus-ridge example](REPRODUCING.md#terrain-shadowing). |
| Collisions | Overlapping replies add in complex IQ. Truth includes collisions so recovery can be scored separately. |
| Receiver | Thermal noise, its own frequency error (ppm), 8-bit quantization and clipping, DC offset, IQ imbalance |

**Outputs:**
- IQ files in the common formats: `cu8` for RTL-SDR and readsb `--ifile`, `cs8`, `cs16` and `cf32`, at configurable rates (2.0, 2.4 and 12 MS/s and more);
- **SigMF** metadata with per-message truth annotations: sample index, aircraft, SNR, frequency offset, and whether it collided.

**Validation:**
- readsb and the MATLAB receiver example both decode the files;
- decode rates follow the truth (SNR, collisions);
- our demodulator (§5) is scored against the same truth.

The repository workflow uses generated IQ files for offline, receive-only testing.

### 22.5 Transponder frequency-stability study

Estimate carrier from the phase across decoded pulses, subtract line-of-sight Doppler and a separately calibrated receiver error, and measure each aircraft's offset, within-flight drift and repeatability across sessions. Synthetic truth checks the estimator. The November 30 capture and aircraft database join found a high-offset tail associated with operator in this sample. Transponder identities and fleet-wide stability remain open. Use longer captures and verify the clock, aircraft geometry and matching database revision. [Method and calibration](REPRODUCING.md#transponder-carrier-frequency-study-method) · [Measured fleet sample](core/README.md#transponder-frequency-study-readme_updatesmd-225)

### 22.6 Hardware and data we still need

| Need | Experiment |
|---|---|
| Surveyed antenna positions and a hardware phase reference for paired IQ | Relative delay, phase and gain calibration, beamforming and angle of arrival on held-out sessions |
| Long captures plus documented, independently checked oscillator reference | Frequency offset, jitter and drift by aircraft and session. Include a stationary-point control when possible. |
| Independent skyline clips with verified aircraft identities and timing | Camera pose, timestamp offset, visible aircraft associations and weather controls |
| Physical RTL-SDR and a host with two spare zero-copy NIC ports | Optional live-ingest and transport characterization |

### 22.7 Ideas from the discussion of 2026-12-02

The professor reported an eight-station Chicago ATSC pilot median of **−0.084 ppm**. The station estimates differed by up to 1.2 ppm, and the median varied by about 0.005 ppm between runs. These are capture-specific calibration observations. For the signed correction and reproducibility details see [ATSC receiver calibration](REPRODUCING.md#atsc-receiver-calibration).

The professor subsequently clarified that the dual-channel recordings use the second Pluto+ with equal-quality RX1 and RX2. See the [research tracker](PROFESSOR_FEEDBACK.md) for the paired-IQ analysis, frequency hypotheses, camera and UI work, and discussion-derived experiments.

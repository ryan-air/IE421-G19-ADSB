# Historical Pipeline Benchmark Against Fall 2025

The benchmark compares the Fall 2025 database and polling path with the C++
publisher and WebSocket gateway on the same synthetic traffic. It measures
delivery to probes and estimates the retired map's update time. It does not
launch the [Group 09 dashboard](../group05/README.md#launch) or measure
browser rendering. See the [historical findings](../results/legacy-baseline/README.md)
and [current signal-recovery measures](../../README_UPDATES.md#current-analytics-plan).

Run from the repository root with Git, Docker Compose and about 3 GB of free disk.
The examples use separate output directories to preserve the published
summaries in `bench/results/legacy-baseline/`.

```bash
# Quick run
RESULTS_DIR="$PWD/build/legacy-check" SCENARIOS="50 200" DURATION=60 bench/legacy/run.sh

# Full sweep of 50, 200, 1,000 and 3,000 aircraft, 120 seconds each, about 25 minutes
RESULTS_DIR="$PWD/build/legacy-full" bench/legacy/run.sh
```

Set `SCENARIOS="6000"` for the heavier load and check feeder lateness in
the report. Each run replaces `bench/legacy/out/` and
`bench/legacy/fall2025/`. Set `KEEP_RAW=1` to retain the raw recordings,
probe CSVs and decoder output in `out/` until the next run.

## What runs

```
adsb-synth → .adsbrec → feeder.py → Beast → readsb
                                              ↓ SBS-1 on port 30003
                                   adsb_streamer_optimized.py
                                              ↓
API probe ← /api/aircraft ← ads/server.js ← Postgres
```

| Piece | Stand-in for | Notes |
|---|---|---|
| `adsb-synth` | Real aircraft | Synthetic traffic around CMI with known ground truth (`core/`) |
| `feeder.py` | RTL-SDR | Sends each frame to readsb's Beast input at the moment it would have arrived |
| readsb v3.16.21 | dump1090 on the Pi | Same software family, default output buffering. Pinned tag, built from source. |
| Postgres 16 | Supabase | Local, SSL on: the Fall 2025 server always connects with SSL |
| Streamer, web server | — | The `fall2025-final` versions use 100-record batches, a one-second flush interval and two-second browser polling. |

**The after pass.** For each fleet size, the same recording is then fed again, in real time, to a fresh readsb, and the new pipeline runs alone:

```
feeder.py ──Beast──▶ readsb ──Beast :30005──▶ adsb-live ──multicast feed──▶ adsb-gateway ──WebSocket──▶ probe.py ws
                                              (decode, track state,          (gap recovery,       (what the map receives)
                                               publisher, retransmit)         conflated fan-out)  + /api/aircraft from memory
```

Both passes use the same readsb build and configuration so the comparison
measures the pipeline downstream of the receiver. To measure Group 09’s
own IQ demodulator, use the [receiver comparison](../../REPRODUCING.md#november-30-real-iq-results).

[The extraction script](extract-fall2025.sh) takes `ads/` and `ads-b-receiver/`
from the Git tag `fall2025-final` (`7b52633`, December 21, 2025) and recreates
`bench/legacy/fall2025/` on every run. Changes to the [archived web app](../../archive/fall-2025/README.md)
or the [streamer](../../ads-b-receiver/README.md) leave this baseline intact.
`environment.json` records the measured revision. Use `FALL2025_REF` to
select a different revision explicitly.

The Fall 2025 code is not modified. Two database fixes are applied at startup, both as separate init scripts:
- [`supabase_roles.sql`](supabase_roles.sql) creates the Supabase roles (`authenticated`, ...) that `schema.sql` grants permissions to.
- [`position_history.sql`](position_history.sql) creates `aircraft_position_history` from the [Fall 2025 report](../../PROJECT_REPORT.md). The original schema omits this table. Without it, a batch containing a position history row fails.

## What is measured

All timestamps are taken inside one container, so every probe shares one clock.

| Probe | Records |
|---|---|
| `probe.py sbs` | Every SBS-1 line readsb emits, with its arrival time |
| `probe.py db` | Polls `aircraft_real` every 100 ms and logs each change of an aircraft's position |
| `probe.py api` | Polls `GET /api/aircraft` (what the map uses) every 100 ms: changes, plus a full snapshot every second |
| `probe.py cpu` | CPU time of readsb, the streamer, and the web server (after pass: readsb, `adsb-live`, the gateway), from `/proc` |
| `probe.py ws` | Reads the gateway WebSocket without browser acknowledgments. Logs position changes with frame arrival times and a full snapshot every second. |

[The analyzer](analyze.py) skips the first 20 seconds of delivery data.
For each position it looks for the same aircraft in the synthetic truth from
60 seconds before to 50 ms after the observation. A nearest match more than
50 m away counts as unmatched. For slow or stationary aircraft it chooses
the most recent candidate within 2 m of the best distance.

- **Latency** starts at the scheduled frame arrival. The historical browser estimate adds a uniform 0–2 s poll wait to measured API latency. The WebSocket estimate adds 0–100 ms and a wait of up to one 60 Hz animation frame to probe arrival. The publisher and gateway also record internal stage timings.
- **Coverage** divides distinct matched positions at each probe by transmitted airborne positions. The database and WebSocket probes can include surface fixes in the numerator. Treat this ratio as a delivery comparison, not an airborne decode rate.
- **Map error** compares the displayed position with the aircraft's interpolated position at the modeled display time.
- **Keeping up:** median database latency early against late in the run (growth means a backlog), CPU per process, and how late the feeder delivered frames.
- **Decoder comparison:** readsb's positions, altitudes, callsigns, and squawks against the new C++ decoder's, both checked against ground truth. readsb's positions are its SBS `MSG,3` (airborne) and `MSG,2` (surface) lines; the new decoder emits both kinds.

### Position by position: `compare-positions.sh`

This separate comparison runs [the matching script](compare_positions.py)
on the host after Docker exits. Install Python 3 and NumPy locally. To
check the analysis scripts without Docker, run
`python3 -m unittest discover -s bench/legacy -p 'test_*.py'`.

`bench/legacy/compare-positions.sh [AIRCRAFT] [SECONDS] [SEED]` (default 300, 90, 5; about a minute plus the duration) feeds one synthetic recording to readsb in this image and replays it through `adsb-replay --out`. `compare_positions.py` then matches every position one to one, by aircraft and coordinates (within 2e-5°, the SBS rounding), and explains whatever is left on each side. Results go to `bench/legacy/out/positions-nN/summary.txt`. At 1,000 aircraft for 60 s (seed 7):

| | Positions |
|---|---|
| New decoder | 84,495 |
| readsb `MSG,3` (airborne) | 77,803: the new decoder looks 8.6% ahead, the old finding |
| readsb `MSG,2` (surface) | 6,994: with them, the new decoder has 0.36% **fewer** |
| Matched one to one | 84,450 |
| Only the new decoder | 45, all surface positions within 0.9 m of the truth, 38 of them among a ground track's first three (readsb prints a surface track only after a few positions) |
| Only readsb | 347: 242 next to a corrupted frame of that aircraft (readsb repairs single-bit errors by default, the new decoder rejects them); 29 where a repaired frame completed readsb's even/odd CPR pair; 76 an unchanged position printed again (the track engine sends only changes); 0 unexplained |

So the two decoders agree position for position; the difference is readsb's single-bit repair, which the new decoder leaves out by default. `FIX=1 bench/legacy/compare-positions.sh 1000 60 7` runs the new decoder with `--fix` (single-bit repair of DF17/18; results in `positions-n1000-fix/`): it then has 0.9994 of readsb's positions; what remains is mostly readsb printing unchanged positions again, and frames with a wrong format bit, which are never repaired.

#### On real traffic

`REC=FILE.adsbrec RECEIVER=LAT,LON FIX=1 bench/legacy/compare-positions.sh` does the same with an existing recording, such as an hour imported from the professor's capture with `adsb-beast-import` (receiver 41.878, −87.647). It is fed to readsb at 1×, so it takes as long as the recording. **Keep the machine awake and the lid open:** a sleep or a closed lid stalls the feeder (`feed.json` `max_lateness_ms`), readsb then drops input ("not enough CPU"), and its side is wrong from there on. `compare_positions.py` warns about it, and `--window FROM:TO` (seconds into the recording) restricts both scripts to a clean stretch. Two runs gave identical numbers over the same stretch.

`compare_fields.py DIR DECODE.jsonl --window FROM:TO` (with `adsb-decode t.adsbrec --fix -o DECODE.jsonl`) compares every other field readsb prints. readsb fills each SBS line from the message it just decoded, not from its track, so this is a decoder comparison: each SBS line is matched to one frame of that aircraft in the second before readsb's output (no frame twice: the earliest unmatched one that agrees on every field the line printed, else the one carrying most of them), and its values are compared with that frame's; with `--fix`, surface speeds are read from the repaired frame. Three readsb habits are modelled: its airborne ground speed is `sqrtf(ns² + ew² + 0.5)`; at 0 kt that is still above 0, so it prints a track of 0°; and its surface speed is the middle of the movement code's interval, where ours is the lower bound.

Evening hour of 2026-11-19 (17:24–18:24 local, 2.0 M frames), seconds 30–2,460 (the rest of that run was spoiled by a host sleep), track engine with readsb's CPR windows and source rules and the expired track's position kept as a reference, `--fix`:

| | |
|---|---|
| Fields readsb printed: callsign, altitude, ground speed, track, vertical rate, squawk | 1,153,351, **all equal** (100.0000%) |
| Positions: new decoder / readsb SBS `MSG,2` + `MSG,3` | 140,878 / 142,568 |
| Matched one to one | 140,779 |
| Ours that readsb also has | **99.93%**. The 99 others: 43 surface positions before readsb's first fix of that aircraft (ours also decodes surface frames against the receiver, readsb only against the aircraft's own position), 15 within 2 m of a readsb position another of ours took, 41 surface or airborne not classified further |
| readsb's that we also have (readsb's 1,786 reprints of a position we sent once left out) | **99.998%** of 140,782. The 3 others: 2 frames whose partner lies beyond the pair window, 1 unexplained |

Before readsb's CPR rules were ported (fixed 10 s / 25 s pair windows, local decoding against a position at most 60 s old, no source ranking) the same stretch gave 99.91% and 99.18%: readsb pairs airborne frames up to 19 s × 500 kt / ground speed apart (at most 30 s), and surface frames up to 50 s at 25 kt or less. Before the expired track's position was kept, the same stretch gave 99.93% and 99.77%: 322 of readsb's positions came from aircraft silent for more than our 60 s track timeout. Their new track had no position yet, while readsb, which keeps the aircraft longer, decoded their lone frames against the previous position for up to 10 minutes. The engine now remembers that position in a fixed table (4,096 entries) and decodes lone airborne frames against it under the same limits (10 minutes, 100 NM) plus the speed limit since it; a position in doubt (the track was re-anchoring after rejected fixes) is not kept (`adsb-replay --no-expired-reference` gives the old behaviour). Over the first 24 hours of the capture this resolves 13,979 more frames (unresolved 33,858 → 19,879) with the same 139 rejected fixes and no new position beyond 500 km or jump faster than 1,000 kt.

**GNSS height.** Positions with GNSS height (TC 20–22) carry it in the same 12-bit field as barometric altitude. readsb and our decoder read it with the 25 ft encoding; pyModeS 3.7 reads it as whole metres. On the first day of the capture (64 such frames): during smooth climbs the 25 ft reading steps 500, 525, 550 … 650 ft while the metres reading goes 406, 410, 413, 416, 472 ft (steps of 3–4 ft, then 56 ft, where the Q bit sits); and for the one aircraft that also sent barometric altitude and its GNSS–baro difference, the 25 ft reading is within 75–325 ft of baro + difference, the metres reading 628 ft or more off. The 25 ft encoding is right.

Finally the recording is replayed through the new pipeline's core alone (`adsb-replay --pipeline --speed 1 --busy-wait`: no network, no readsb), for context.

## Caveats

- **Lower bound on production latency:** Postgres is local. In production every batch crossed the internet to Supabase.
- **Browser columns:** estimates, as described above. Rendering itself is not included for either system, nor the Fall 2025 map's 2 s marker animation (the new map moves markers immediately).
- **readsb buffering is in both paths:** with default settings it batches its output, which accounts for most of the new pipeline's WebSocket latency. The [direct IQ path](../../REPRODUCING.md#iq-into-the-live-pipeline) measures latency without this step.
- **Probe resolution:** about 100 ms, which adds about 50 ms on average to database and API latencies (in both passes). The WebSocket probe has no polling delay.
- **Machine dependence:** throughput limits and CPU use depend on the machine. The latency structure (batch flush, rate limit, polling) is machine-independent.
- **One system at a time:** the two passes run sequentially on the same input, so neither competes with the other for CPU. Background load on the host still affects both.
- **CPU:** `adsb-live`'s track-state thread spins instead of sleeping, so it uses one core even at light load (a latency-for-CPU trade, as in feed handlers).
- **Load-generator limit:** at very high load the Python feeder itself may fall behind, so check "feeder lateness" in the report. Where it is large, that run measures the feeder, not the pipeline.

# Historical Pipeline Benchmark Against Fall 2025

Measures the Fall 2025 system as delivered (the "before") and the new pipeline end to end (the "after"), on the same synthetic traffic, frame by frame against ground truth (README_UPDATES.md §11.5). See the [historical results](../results/legacy-baseline/report.md) and [current signal-recovery measures](../../README_UPDATES.md#current-analytics-plan).

```bash
bench/legacy/run.sh                                   # full sweep: 50, 200, 1000, 3000 aircraft, 120 s each, both systems (~25 min)
SCENARIOS="6000" bench/legacy/run.sh                   # heavier load: needs ~2 GB free disk; check feeder lateness
SCENARIOS="50 200" DURATION=60 bench/legacy/run.sh    # quick run
```

Requires Docker and about 2 GB of free disk. Results go to `bench/results/legacy-baseline/`. Each run's raw logs are deleted once analyzed; set `KEEP_RAW=1` to keep them in `bench/legacy/out/` (not committed).

## What runs

```
adsb-synth ──.adsbrec──▶ feeder.py ──Beast──▶ readsb ──SBS-1 :30003──▶ adsb_streamer_optimized.py ──▶ Postgres
 (traffic +            (real-time pace)     (dump1090                   (Fall 2025, production flags:      │
  ground truth)                              stand-in)                   --batch-size 100 --flush 1.0)      ▼
                                                                                         ads/server.js  /api/aircraft
                                                                                         (Fall 2025)    (the map polls every 2 s)
```

| Piece | Stand-in for | Notes |
|---|---|---|
| `adsb-synth` | Real aircraft | Synthetic traffic around CMI with known ground truth (`core/`) |
| `feeder.py` | RTL-SDR | Sends each frame to readsb's Beast input at the moment it would have arrived |
| readsb v3.16.21 | dump1090 on the Pi | Same software family, default output buffering. Pinned tag, built from source. |
| Postgres 16 | Supabase | Local, SSL on: the Fall 2025 server always connects with SSL |
| Streamer, web server | — | Run exactly as delivered: `ads-b-receiver/` and `ads/` from the git tag `fall2025-final` |

**The after pass.** For each fleet size, the same recording is then fed again, in real time, to a fresh readsb, and the new pipeline runs alone:

```
feeder.py ──Beast──▶ readsb ──Beast :30005──▶ adsb-live ──multicast feed──▶ adsb-gateway ──WebSocket──▶ probe.py ws
                                              (decode, track state,          (gap recovery,       (what the map receives)
                                               publisher, retransmit)         conflated fan-out)  + /api/aircraft from memory
```

readsb is the same build and configuration in both passes; it stays in the "after" path as the receiver stand-in until the project's own demodulator (Workstream A) replaces it. The gateway runs on the image's Node.js, the same one that runs the Fall 2025 web server.

**The Fall 2025 code comes from the git tag `fall2025-final`, not from the working tree.** The tag points at the last commit of the Fall 2025 GitLab repository (`7b52633`, 2025-12-21). `run.sh` extracts `ads/` and `ads-b-receiver/` from it with `git archive` into `bench/legacy/fall2025/` (gitignored, recreated every run), and the image, the database schema and the processes all use that copy. The working-tree `ads/` and `ads-b-receiver/` may be changed by later work, and the "before" numbers stay those of the delivered system. `environment.json` records the tag and commit measured. Override with `FALL2025_REF=<ref>` only to measure something else on purpose.

The Fall 2025 code is not modified. Two database fixes are applied at startup, both as separate init scripts:
- [`supabase_roles.sql`](supabase_roles.sql) creates the Supabase roles (`authenticated`, ...) that `schema.sql` grants permissions to.
- [`position_history.sql`](position_history.sql) creates `aircraft_position_history`. The streamer writes this table and the server reads it, but `ads-b-receiver/schema.sql` does not create it. The definition is taken from PROJECT_REPORT.md. **This is a bug in the committed schema:** a fresh deployment from the repository fails on every batch insert.

## What is measured

All timestamps are taken inside one container, so every probe shares one clock.

| Probe | Records |
|---|---|
| `probe.py sbs` | Every SBS-1 line readsb emits, with its arrival time |
| `probe.py db` | Polls `aircraft_real` every 100 ms and logs each change of an aircraft's position |
| `probe.py api` | Polls `GET /api/aircraft` (what the map uses) every 100 ms: changes, plus a full snapshot every second |
| `probe.py cpu` | CPU time of readsb, the streamer, and the web server (after pass: readsb, `adsb-live`, the gateway), from `/proc` |
| `probe.py ws` | After pass: connects to the gateway's WebSocket as a browser does; logs every position change with the arrival time of its frame, and a full snapshot of the table every second |

`analyze.py` matches every position shown at each stage to the **transmitted frame it came from**. Per aircraft, the source is the ground-truth position nearest the shown one: frames are at least 0.4 s apart (about 100 m at airliner speed) and CPR error is about 5 m, so the match is unambiguous. Anything farther than 50 m is counted as unmatched, not guessed. From that it computes:
- **Latency** from frame received to visible, at each stage. Before: readsb output, database, API, and the browser (API plus the map's uniformly distributed 0–2 s poll wait). After: WebSocket arrival, the same API probe against the gateway, and the browser (WebSocket arrival plus the new map's render wait: uniform 0–100 ms plus one animation frame). Inside the new pipeline, `adsb-live` reports receive → track state and the gateway reports publish → book and publish → WebSocket write.
- **Coverage:** the share of transmitted positions that ever reach the database (before) or the WebSocket (after). The generator models reception loss, so neither reaches 100%.
- **The map view:** how old the shown position is, and how far it is from where the aircraft actually is at that moment. The browser variant holds each snapshot until the next 2 s poll.
- **Keeping up:** median database latency early against late in the run (growth means a backlog), CPU per process, and how late the feeder delivered frames.
- **Decoder comparison:** readsb's positions, altitudes, callsigns, and squawks against the new C++ decoder's, both checked against ground truth. readsb's positions are its SBS `MSG,3` (airborne) and `MSG,2` (surface) lines; the new decoder emits both kinds.

### Position by position: `compare-positions.sh`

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
- **readsb buffering is in both paths:** with default settings it batches its output, which accounts for most of the new pipeline's WebSocket latency. Removing it is Workstream A's job, not this benchmark's.
- **Probe resolution:** about 100 ms, which adds about 50 ms on average to database and API latencies (in both passes). The WebSocket probe has no polling delay.
- **Machine dependence:** throughput limits and CPU use depend on the machine. Rerun on the benchmark host for the final report. The latency structure (batch flush, rate limit, polling) is machine-independent.
- **One system at a time:** the two passes run sequentially on the same input, so neither competes with the other for CPU. Background load on the host still affects both.
- **CPU:** `adsb-live`'s track-state thread spins instead of sleeping, so it uses one core even at light load (a latency-for-CPU trade, as in feed handlers).
- **Load-generator limit:** at very high load the Python feeder itself may fall behind, so check "feeder lateness" in the report. Where it is large, that run measures the feeder, not the pipeline.

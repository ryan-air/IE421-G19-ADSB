# Before / After: Findings

These runs characterize historical feed delivery and browser update behavior. The [current project results](../../../README.md#measured-results) cover Group 09 receiver recovery, timing alignment and RF analytics.

The [saved comparison](report.md) used revision `f572366` of the project
and `7b52633` of the Fall 2025 tracker. The [environment](environment.json)
records the tools and seed. The [benchmark](../../legacy/README.md) replayed
120 s of synthetic traffic through readsb for each system in turn and
excluded the first 20 s from the delivery measurements.

- **Fall 2025** · Python streamer → Postgres → Node API → modeled two-second polling.
- **WebSocket pipeline** · `adsb-live` → multicast feed with gap recovery → `adsb-gateway` → WebSocket probe.

The harness matched observed positions against the generator's ground
truth. It measured arrival at a WebSocket probe and modeled both maps'
update delays. The [current dashboard](../../group05/README.md#launch)
uses a different renderer.

## Before vs. after (medians, 50–3,000 aircraft)

| Measure | Fall 2025 | New pipeline |
|---|---|---|
| Frame received → estimated map update | 1.10–1.59 s | **69–88 ms** (about 16–18× faster at matched fleet sizes) |
| Frame received → WebSocket probe | – | **4.8–29.6 ms** |
| `/api/aircraft` (the Fall 2025 endpoint, polled every 100 ms) | 84–572 ms | 56–78 ms (now answered from memory) |
| Matched positions / transmitted airborne positions | 17% at the database | **76–78%** at the WebSocket probe |
| Estimated map position error | 461–540 m | **66–69 m** |
| Inside the new pipeline: receive → track state | – | 33–67 µs |
| Inside the new pipeline: publish → WebSocket write (gateway) | – | 165–369 µs |

**Coverage caveat.** Both probes can count surface fixes while the denominator
counts only airborne transmissions. The saved report's decoder comparison also
omitted readsb surface positions. See the [corrected comparison](../../legacy/README.md#position-by-position-compare-positionssh)
before interpreting the counts as evidence about receiver performance.

**Buffering.** Median WebSocket latency fell from 29.6 ms at 50 aircraft
to 4.8 ms at 3,000. The readsb output buffer flushes at 1,280 bytes or 50 ms
and fills sooner under load. The [direct IQ study](../../../REPRODUCING.md#iq-into-the-live-pipeline)
bypasses readsb and starts its timing at the replay sample clock.

> **Exclude p99 and higher percentiles from this comparison.** The Docker
> host missed the 1 ms p99 release-lag threshold at every fleet size
> (2.9–24.7 ms). The [dual Xeon reruns](../2026-12-20-xeon.md#core-reruns)
> measured core replay and saturation separately. They do not validate
> browser latency.

## Fall 2025 findings

An earlier Fall-2025-only sweep also covered [6,000 aircraft](n6000/metrics.json)
(about 24,200 frames per second). Its ranges below come from that earlier
sweep. The 50–3,000 aircraft files here belong to the later comparison above.

The test ran on an Apple M2 laptop in a Docker Desktop Linux VM. Local Postgres
excluded the network round trip to Supabase. CPU use and load limits are
specific to this host.

### Headline numbers (range across 50–6,000 aircraft)

| Measure | Fall 2025 system |
|---|---|
| Frame received → estimated map update | **1.07–1.57 s** median, 2.05–2.88 s p99 |
| Matched database positions / transmitted airborne positions | **17%** |
| Age of the position the map shows | **1.8–2.2 s** median, about 12.5 s p99 |
| Distance between the map and the aircraft's real position (in the browser) | **454–517 m** median, about 2.6–2.7 km p99 |
| Correctness | Every shown position matched a synthetic transmission within 50 m |

For context, the new pipeline's core alone (replayed from a file, no network) takes the same frames from received to track state updated in about 0.4–1.2 µs median.

### What the measurements show

1. **Polling dominated the estimated delay.** The browser's two-second poll added about one second on average, on top of database latency and API access.
2. **The batch filled sooner at high load.** With a 100-aircraft limit and a one-second timeout, median database latency fell from 570 ms at 50 aircraft to 66 ms at 6,000.
3. **Rate limiting dropped useful reports.** Position, velocity and identity messages competed for one update per aircraft per second. A position could be several seconds old by the time it appeared.
4. **Database latency was stable at 6,000 aircraft.** The median was 67 ms in the first quarter and 66 ms in the last. The streamer used 25% of one core, the web server 19% and readsb 6%. This short run did not determine sustained capacity.
5. **Timing varied between sweeps.** The worst one-second database median was 811 ms at 50 aircraft in the earlier sweep and 983 ms at 50 aircraft in the [saved comparison](report.md#keeping-up-under-load).
6. **The original schema is incomplete.** Batches that write history need `aircraft_position_history`. The harness adds the [missing table](../../legacy/position_history.sql).
7. **Counting surface positions matters.** At 6,000 aircraft the C++ decoder reported 1,017,606 positions against 941,906 in the original readsb count. That analysis included only airborne SBS `MSG,3` for readsb. In a follow-up at 1,000 aircraft that included surface `MSG,2`, the C++ decoder produced 0.36% fewer positions than readsb. The main differences were single-bit repair and repeated positions. [The analyzer](../../legacy/analyze.py) now includes both types in the decoder comparison.

## Rerunning

```bash
RESULTS_DIR="$PWD/build/legacy-check" bench/legacy/run.sh
```

The default sweep is 50, 200, 1,000 and 3,000 aircraft, both systems, and takes about 25 minutes. Add the 6,000 run with `SCENARIOS="50 200 1000 3000 6000"`. The command above saves new results separately from the published data. See the [benchmark guide](../../legacy/README.md) for options and prerequisites.

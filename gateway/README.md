# WebSocket gateway

The gateway receives live or replayed tracks, keeps them in memory and
publishes updates to the [Group 09 dashboard](../bench/group05/README.md#launch).
The dashboard runs on port 8001. Port 8080 provides data and diagnostics.
The [Fall 2025 UI](../archive/fall-2025/README.md) is archived.

## Quick start

Run `./start.sh` from the repository root to start the [dashboard](../bench/group05/README.md#launch),
gateway and Workbench together. This starts a listener for tracks on
`127.0.0.1:41900`. To populate the map, open a recording in the Workbench
or supply a [track publisher](../bench/group05/README.md#manual-setup-and-test-flight).
Use `./stop.sh` to stop the managed services.
[Workbench replay](../bench/iq-gui/USER_GUIDE.md#open-the-workbench-in-the-dashboard)
starts its own local gateway on an automatically assigned port. The map
switches back to the usual feed when you select **Return to usual feed**.

To run only the gateway with Node 22+, start it from the repository root
with the managed services stopped. The gateway uses Node's built-in modules.

```bash
node gateway/bin/adsb-gateway.mjs --feed 127.0.0.1:41900
```

Check [health](http://127.0.0.1:8080/api/health) and
[feed statistics](http://127.0.0.1:8080/gateway/stats). Connect the viewer
to `ws://127.0.0.1:8080/gateway/map/ws` and publish tracks on the same feed.
Clients that need the full track table use `ws://127.0.0.1:8080/gateway/ws`.
Without `--feed`, the gateway subscribes to multicast `239.19.0.1:41900`.
Use `--aircraft-types FILE` to override the default
`data/aircraft-types-by-hex.json` registry lookup for the REST API.

| Tool | What it does |
|---|---|
| `bin/adsb-gateway.mjs` | The gateway. `--help` lists options: feed, retransmit and snapshot addresses, `--listen` (default `127.0.0.1:8080`), `--flush-ms`, `--high-water`, fault injection (`--drop-rate` ...), `--until-end`. The last line printed on exit is the book digest. |
| `bin/adsb-ws-client.mjs` | A browser stand-in that subscribes to `/gateway/ws` by default. It measures publish-to-receive latency and prints the table's digest. `--slow-ms N` simulates a slow client and `--window N` sets its flow-control window (0 = off). |

`/` returns gateway metadata. `/gateway/stats` returns subscriber, fan-out
and latency counters as JSON. Compare `/gateway/digest` to the publisher's
book digest at the same session and sequence using the **full** track table.

## How it works

**Map feed.** The dashboard uses `/gateway/map/ws`. Snapshots, replay catch-up and deltas all show the same map projection as of their sequence. Airborne coordinates expire once the feed event clock is more than 15 seconds past their last position fix. A fresh fix immediately restores the marker and ground tracks remain eligible. The full-state `/gateway/ws` and recovery digest still include suppressed tracks. Older publishers signal changed coordinates only. Rebuild the publisher to signal a verified repeat fix at unchanged coordinates. A recovery snapshot with no evidence of a recent fix waits for the next one.

**Feed side.** `src/feed.mjs` is a port of the C++ `SubscriberCore` (`core/src/feed/subscriber.cpp`), rule for rule. It handles in-order apply, buffering ahead of `expected`, retransmit requests with timeouts and chunking, the NAK → TCP snapshot fallback, sessions (restart, stale packets, 8 retired sessions), end of session, and the forged-sequence bound. `src/feed_client.mjs` adds sockets. Its snapshot fetch is asynchronous, so the feed keeps being buffered while a snapshot is in flight. The book keeps raw wire bytes, so its digest equals the C++ `FeedBook::digest()` of the same state.

**Fan-out.** Each client has a set of ICAO addresses that changed since its
last frame. A flush sends the latest update or a delete for each address.
The client's table then reflects its chosen view at `as_of_seq`. This
conflation keeps a slow client's pending changes proportional to the number
of distinct aircraft, even if an aircraft updates several times per flush.

**Replay history.** With `--replay-history`, the gateway keeps checkpoints
at least one event second apart over the last 20 event seconds. A late
client can receive a sequence of historical snapshots, spaced 150 ms apart,
followed by the current snapshot and then deltas. A restart or recovery
snapshot clears the checkpoints. [Workbench replay](../bench/group05/dashboard-replay.cjs)
enables this option automatically.

**Flow control.** A client that opts in keeps at most `window` frames unacknowledged. While it is behind, its changes are conflated into the next frame. Without this, a slow browser's backlog hides in kernel socket buffers, which on loopback autotune to megabytes. A client stalling 3 ms per frame then fell more than 18 s behind. With a window of 8 it stays about 20 ms behind (8 frames × its own 3 ms). The [dashboard browser client](public/live-feed.js) and `adsb-ws-client` both use window 8 and acknowledge every 4 frames. Clients without flow control are still served: the gateway writes a frame only once the previous one is in the kernel (`--high-water 0`). A client stuck for 10 s (`--stuck-ms`) is disconnected.

**Browser feed.** The dashboard adapter stages `public/live-feed.js` and
`public/gateway_protocol.mjs` beside its own renderer. The client connects
to the configured WebSocket, maintains the latest table, acknowledges
frames and reconnects with backoff. It schedules updates on animation
frames at most once per 100 ms by default. The viewer can override the
interval with `?render_ms=N`.

`/api/aircraft`, `/api/aircraft/:hex/trail` (from an in-memory ring of 200 positions per aircraft), `/api/statistics` and `/api/health` are answered from memory in the Fall 2025 JSON shapes. Aircraft objects also carry the feed v1 fields the Fall 2025 API did not have: `heading` (degrees) with `heading_ref` (`true`/`magnetic`), `airspeed` (kt) with `airspeed_type` (`tas`/`ias`) and `air_data_source` (`adsb`/`comm_b`), `nic`, `adsb_version`, `nac_p`, `sil` with `sil_type` (`per_hour`/`per_sample`) and `nuc_p` (null when unknown). `/api/aircraft/enriched` adds each aircraft's `trail` and `probabilityCone`, and `/api/collisions/kalman` returns the Kalman collision warnings, both in the Fall 2025 shapes (see *Probability cones and collisions*). Trail points carry `event_ms`, the feed's event time of the position (TrackUpdate `event_ts_ns`, whole ms).

### Probability cones and collisions

These REST endpoints reproduce the archived prediction experiments. The
dashboard computes its own [six-second forecasts](../bench/group05/README.md#kalman-forecast-comparison)
in a browser worker and evaluates visible aircraft with its
[conflict model](../bench/group05/conflict-model.js).

`src/prediction.mjs` is the Fall 2025 model ([original modules](../archive/fall-2025/ads/)) without its mathjs dependency: a constant-velocity Kalman filter in ECEF trained on the aircraft's history, predicted forward to "now", then 20 steps over the horizon with 95% (chi-squared 7.815) or 99% radii; collisions are the first step at which two cones meet within the vertical separation rule (1,000 ft, 2,000 ft above FL290). Its matrices act on each axis separately, so the port runs three 2-state filters, with each entry computed from the same terms in the same order as the 6x6 products. `test/prediction.test.mjs` runs the original modules (with a small matrix library standing in for mathjs) on the same inputs and requires identical numbers, cones and collision lists alike.

What differs from the archived server is where the inputs come from:

- **History:** the in-memory trail (200 positions, about 100 s at ADS-B rates) instead of Postgres. Enriched uses the trail points of the last 120 minutes, collisions those of the last 10 minutes and only aircraft with an altitude, updated in the last 2 minutes and with at least 2 positions in the window, as the server's queries did.
- **Aircraft on the ground** (feed flag `on_ground`) take no part in the collision check. The archived implementation checked every pair. In the recorded traffic, many warnings involved aircraft parked at Midway or arrivals passing overhead. The response counts excluded aircraft in `on_ground_excluded`.
- **Time:** event time. "Now" is the newest `event_ts_ns` in the book and history timestamps are the trail points' `event_ms`; the server used `Date.now()` and database timestamps. Cones of a replayed recording therefore start from where the aircraft were at the replay's time, not from the wall clock.
- **Parameters:** `cones=false`, `trails=false`, `prediction_time` (s, default 300) and `confidence` (default 0.95) on enriched; `time_horizon` and `confidence` on collisions, parsed as the server did. `window` is ignored (the book holds the current aircraft).
- **Cost:** nothing runs on the feed path. A request computes the cones it needs and keeps each for `coneCacheMs` (2 s; the server kept them 3 s), keyed by the trail points used, so the collision check reuses the enriched cones when the windows hold the same points. Collision results are kept for `collisionCacheMs` (2 s). Cones are computed in slices of `predictionSliceMs` (4 ms), yielding to the event loop in between. Pairs whose cones' bounding boxes do not overlap are skipped (same result as checking every pair). `/gateway/stats` reports `prediction` counters and the last computation times. On the laptop (loaded, load average 6–17), with 1,000 aircraft and 200-point trails: a cone costs about 40 µs, all 1,000 about 40 ms; the collision check over cached cones about 10 ms. The enriched response itself takes about 115 ms to serialize even with `cones=false` (200,000 trail points); the cones add about 20 ms of JSON.

The only JavaScript resources served are `/gateway/live-feed.js` and
`/gateway/gateway_protocol.mjs`. The former `--map-dir` option was removed.

## Protocol (gateway → browser)

Defined in `public/gateway_protocol.mjs`, which the gateway and the browser share.

Each binary WebSocket message is one frame. All integers are little-endian, like the feed.

| Offset | Field | Type | Meaning |
|---|---|---|---|
| 0 | `kind` | u8 | `'S'`: snapshot, replace the whole table. `'D'`: delta, apply on top. |
| 1 | `version` | u8 | 0 |
| 2 | `flags` | u16 | bit 0 `STALE`: the gateway is recovering from feed loss. bit 1 `ENDED`: the publisher's session ended. |
| 4 | `count` | u32 | Messages that follow |
| 8 | `as_of_seq` | u64 | Sequence of the feed message reflected in this full or map view |
| 16 | messages | | `count` × (u16 length + message), each a `TrackUpdate` (`'U'`) or `TrackDelete` (`'D'`) |

On `/gateway/ws`, updates carry the original 72 bytes from the
[feed](../protocol/feed_spec.md). On `/gateway/map/ws`, an update can append
[forecast observations](#forecast-observations-for-the-map). Always use the
length prefix. The gateway constructs 16-byte deletes for removed addresses,
including markers that expire only in the map view.

The first **binary** frame on a connection is a snapshot. A new snapshot follows a publisher restart or a gateway snapshot recovery.

On connect and once per second when writable, the gateway sends a text JSON
object with `type` set to `status`, plus `session`, `as_of_seq`, `mode`, `stale`,
`ended`, `tracks`, `clients` and `time_ms`. The status counts the full book.
During replay catch-up the status can be ahead of the last binary frame.

Messages from the client:
- **Hello**, text: `{"type":"hello","window":N}` with 1 ≤ N ≤ 64. Turns on flow control.
- **Ack**, binary, 5 bytes: `'A'` + u32 = binary frames processed since the connection opened (cumulative). Send one at least every ⌈N/2⌉ frames.
- An ack for frames never sent, a bad window, or non-JSON text closes the connection (1008, 1008, 1007). Unknown JSON types are ignored.

The server accepts client messages up to 64 KiB.

The [recorded-pass display](../bench/group05/README.md#full-pass-rf-statistics)
reads channel IDs, SNR and carrier estimates from offline RF measurements.
The track messages alone cannot identify which channels decoded a reply.

## Measured (MacBook, laptop numbers)

| Path | Result | Conditions |
|---|---|---|
| publish → gateway book | p50 40 µs | Unicast loopback, publisher at 10× real time, 200 aircraft |
| publish → WebSocket client (`adsb-ws-client`, Node) | p50 95 µs, p99 about 2 ms | Same run |
| Slow client (stalls 3 ms per frame), no flow control | over 1 s behind (p50); max 18.6 s | 300 aircraft, 15× real time |
| Slow client, window 8 | p50 19–25 ms | Same run |
| Archived map benchmark (150 aircraft) | markers at the latest position (0 m off); one full render 8 ms | Built-in browser pane |
| Fall 2025 system, for comparison | 1.1–1.6 s frame → map | `bench/results/legacy-baseline/` |

**Caveats.**
- These are laptop numbers, and the machine was under background load (load average 5–12). The same run varied by 10× in median between repetitions, so treat the table as orders of magnitude.
- `check-gateway.sh` runs three gateways, four clients and a 15× publisher at once. There, every client's median is tens of milliseconds, because the machine is saturated.
- Latency is measured against the publisher's clock (`publish_ts_ns`, CLOCK_MONOTONIC_RAW). The CLI looks for `adsb-clock` under `core/build/release/tools/` and `core/build/debug/tools/`. Supply `--clock-helper PATH` for a different build. Without the helper, latencies are labelled "uncalibrated".
- Browser render-to-pixels time is not measured. A hidden browser tab throttles animation frames, and renders follow.

## Tests

Run from the repository root. The integration script needs the
[release build](../core/README.md#using-the-tools), including `adsb-synth`,
`adsb-replay`, `adsb-publish` and `adsb-clock`.

```bash
node --test --test-timeout 60000 gateway/test/*.test.mjs
gateway/scripts/check-gateway.sh core/build/release # integration against the C++ publisher (26 checks)
```

- `test/subscriber.test.mjs`: every rule of the C++ subscriber's scenario tests, plus the randomized simulation. The simulation covers loss, duplication, reordering, outages, restarts and late joins, and checks in-order apply and PrefixOfPublisher at every step.
- `test/feed.test.mjs`: framing, the golden packet, the book and its digest, and snapshot parsing under every chunking and malformation.
- `test/websocket.test.mjs`: RFC 6455 framing, control frames, fragmentation, limits, close codes, and interoperability with Node's built-in WebSocket client.
- `test/gateway.test.mjs`: the whole gateway on real sockets against a JS publisher with retransmit and snapshot servers. Covers loss, the ring overrun → snapshot path, a late join, a restart, end of session, a slow client (bounded and conflated), stuck clients, flow-control rules, the REST endpoints, and the two allowed browser scripts.
- `test/prediction.test.mjs`: cones and collision lists identical to the Fall 2025 modules on every path (history, unsorted history, history too old, one fix, no altitude; several horizons and confidence levels; 120 aircraft, every pair); a straight flight's cone points along its track and widens; converging aircraft are reported, diverging or vertically separated ones are not; the gateway's endpoints from its trails in event time, the caches, `cones=false`, and the 2-minute activity rule.
- [`test/fanout.test.mjs`](test/fanout.test.mjs) covers flow control, replay catch-up, marker expiry and restoration with stub connections.
- [`test/live_feed.test.mjs`](test/live_feed.test.mjs) checks the browser client's rendering cadence, acknowledgments, reconnects and configured gateway address.
- `scripts/check-gateway.sh`: the real C++ publisher over multicast, with 1% loss, a 2,048-message ring, a gateway losing bursts of 4,000 datagrams, a late-joining gateway, a slow client, and a restart. Every gateway's book and every client's table must equal the publisher's book byte for byte. The restart run must also equal a plain deterministic replay. It runs in CI (job `gateway`).

## Limits

- **Network exposure:** no TLS and no authentication. The gateway listens on 127.0.0.1 by default.
- **One process:** Node is single-threaded, so feed processing and fan-out share one core. At real-world rates (hundreds to a few thousand messages a second) this is far from the limit.
- **Track history.** The gateway keeps 200 trail points per aircraft by default (`--trail-points N`). The dashboard’s optional [PostgreSQL source](../bench/group05/POSTGRES.md) reads committed positions separately.
- **Feed choice:** the gateway works on either feed. The plan (§9.6) has it subscribe to the conflated feed: publish one with `--conflate 239.19.0.3:41910` and start the gateway with `--feed 239.19.0.3:41910 --retransmit 127.0.0.1:41911 --snapshot 127.0.0.1:41912`. It conflates per client in either case. On ADS-B traffic, the 10 Hz conflated feed carries 96% of the full feed's updates, so it caps per-aircraft rates more than it saves bandwidth.

An independent review found two flow-control bugs, both fixed with regression tests in `test/fanout.test.mjs`:
- a client skipped once was not retried, so it could stall on a quiet feed;
- an ack did not re-send a pending change of flags only, such as ENDED.

## Forecast observations for the map

Workbench replays negotiate supplemental observations with the locally built
publisher. For a live receiver, pipe publisher output into the matching gateway
and use the existing UDP feed for sequenced track updates. Run this in place
of the standalone gateway above. Set `iq` to a SigMF recording or `rtlsdr`
for a [librtlsdr build](../core/README.md#iq-into-the-live-pipeline-readme_updatesmd-51).
Supply the antenna latitude and longitude in degrees and ellipsoid height
in whole metres to enable Doppler. A raw file also needs `--iq-format` and its
sample rate via `--iq-rate`.

```sh
ADSB_FORECAST_OBSERVATIONS=1 core/build/release/tools/adsb-live --iq "$iq" \
  --receiver "$lat,$lon" --receiver-height-m "$height_m" --publish 127.0.0.1:41900 | \
  node gateway/bin/adsb-gateway.mjs --feed 127.0.0.1:41900 --forecast-stdin
```

The gateway joins observations on publisher session, ICAO address and event
time. Only the map WebSocket adds an optional `F1` UTF-8 JSON tail to the
72-byte track record. The sequenced UDP feed, recovery digest and raw
WebSocket retain their original bytes. Missing, expired and future metadata
are excluded. [Observation handling](src/forecast_observations.mjs)

### Short-horizon turn-aware forecasts

The REST gateway can evaluate the fixed-noise three-mode horizontal tracker from the original replay with `--map-forecast shadow`. It computes a six-second forecast alongside the current predictor. `/gateway/stats` exposes cumulative eligible and invalid counts, plus timings and the largest endpoint difference from the last enriched request. Each enriched request with cones enabled triggers a comparison.

For an isolated display test, start with `--map-forecast turn-aware` and request `/api/aircraft/enriched?prediction_time=6`. The turn-aware model uses recent position and actual speed/track change events. Sparse or stale observations use the existing forecast. Horizontal uncertainty determines the candidate radius, and the gateway supplies the baseline altitude. The experimental model applies to explicit requests from one to six seconds. The enriched endpoint defaults to 300-second forecasts. Use `--map-forecast constant-velocity` to select the standard mode. [Validation results](../bench/results/kalman-forecast-pilots/turn-default/README.md)

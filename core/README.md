# C++ ADS-B Analytics and Replay

The C++20 tools generate and demodulate raw 1090 MHz IQ, decode Mode S frames,
build tracks and replay results. The project measures recovery against
known synthetic transmissions and checks field detections against other
receivers and decoders. A sequenced feed delivers tracks to the
[gateway](../gateway/README.md) and dashboard.

[Build and test](#build-and-test) · [Synthetic recovery check](#synthetic-recovery-check) · [Replay commands](#using-the-tools) · [Field comparisons](../REPRODUCING.md#real-iq-demodulator-comparison) · [Xeon results](../bench/results/2026-12-20-xeon.md)

Run examples from `core/` unless a different directory is specified.
Numbered workstreams refer to the [engineering plan](../README_UPDATES.md#earlier-engineering-plan).

## What is here

### Foundations (M0)

| Component | Header | What it is |
|---|---|---|
| SPSC ring | [`adsb/common/spsc_ring.hpp`](include/adsb/common/spsc_ring.hpp) | Lock-free single-producer/single-consumer ring: cache-line-separated indices, cached remote index, acquire/release only, batch push/pop, zero-copy `front()`/`pop()` |
| Latency histogram | [`adsb/common/histogram.hpp`](include/adsb/common/histogram.hpp) | Fixed-memory log-linear (HdrHistogram-style) histogram: 0.2% precision, exact min/max, nearest-rank percentiles, `merge()` |
| Clocks | [`adsb/common/clock.hpp`](include/adsb/common/clock.hpp) | `mono_ns()`, `ticks()` (TSC / `CNTVCT_EL0`), fixed-point `TickConverter` |
| CRC-24 | [`adsb/modes/crc24.hpp`](include/adsb/modes/crc24.hpp) | Compile-time 1 KB table, frame syndrome, bitwise reference |
| Altitude / squawk | [`adsb/modes/altitude.hpp`](include/adsb/modes/altitude.hpp) | AC12/AC13 (Q-bit and Gillham) decode and encode, ID13 ↔ squawk |
| CPR | [`adsb/modes/cpr.hpp`](include/adsb/modes/cpr.hpp) | Global and local decoding, airborne and surface, table NL, encoder |
| Mode S decoder | [`adsb/modes/decoder.hpp`](include/adsb/modes/decoder.hpp) | Frame → fixed-size `DecodedMsg`: DF0/4/5/11/16/17/18/20/21/24, ADS-B TC 0–22, 28, 29 (target state) and 31 (operational status), Comm-B registers 1,0 1,7 2,0 3,0 4,0 5,0 6,0 (inferred), optional single-bit repair |
| Beast parser | [`adsb/ingest/beast.hpp`](include/adsb/ingest/beast.hpp) | Resumable Beast (port 30005) parser and encoder |
| Live Beast ingest | [`adsb/ingest/beast_tcp.hpp`](include/adsb/ingest/beast_tcp.hpp) | TCP client for readsb/dump1090 Beast output: frames stamped with receive time, automatic reconnect with exponential backoff, `poll()` or busy-poll receive |

### Data path (M1–M4 groundwork)

| Component | Header | What it is |
|---|---|---|
| Frame encoders | [`adsb/modes/encoder.hpp`](include/adsb/modes/encoder.hpp) | The decoder's inverse: identification, airborne/surface position, velocity, DF11, DF4, DF5, with correct parity. Reproduces the published example frames byte for byte. |
| Recording format | [`adsb/record/recording.hpp`](include/adsb/record/recording.hpp) | `.adsbrec`: header with receiver position, length-checked records, CRC-32 footer, mmap reader, recovery of truncated files. Version 2 (written since 2026-12) adds a flags byte per record: repaired or bits flipped by the demodulator; version 1 files still read (flags 0). Python scripts read it through [`scripts/adsbrec.py`](scripts/adsbrec.py) (same checks as the C++ reader; also `adsbrec.py --payloads/--rx FILE`), so a format change touches one Python file |
| Synthetic traffic | [`adsb/sim/synth.hpp`](include/adsb/sim/synth.hpp) | Aircraft on realistic paths around a receiver: DO-260B-like message rates, range-dependent loss, A/B receiver lines, corruption, per-line 12 MHz clocks with drift, and **ground truth** |
| Track store | [`adsb/state/track_store.hpp`](include/adsb/state/track_store.hpp) | Open-addressing table (Fibonacci hash, backward-shift deletion) with a 64-byte hot record; `std::unordered_map` baseline with the same interface |
| Track engine | [`adsb/state/track_engine.hpp`](include/adsb/state/track_engine.hpp) | CPR pairing, Address/Parity validation, duplicate filter, per-field out-of-order rejection, position plausibility with readsb-style bad-position handling (a rejected frame is not kept for pairing; after repeated rejections both CPR frames are dropped and the next global fix from two new frames re-anchors the track; CPR fields 0/0 ignored; surface frames decode against the track's position, then the receiver's), readsb's CPR windows and source rules (airborne pairs up to 19 s × 500 kt / ground speed, at most 30 s; surface 25 s, 50 s at ≤ 25 kt; local decoding against the track up to 10 min (surface frames 60 s, then against the receiver) and 100 NM; the 200 kt surface jump limit only between two surface positions; ADS-B frames and positions win over ADS-R/TIS-B for 15 s), altitude plausibility (readsb's source ranking and climb-rate / reliability score), timing-wheel expiry, `TrackUpdate`/`TrackDelete` output |
| Feed messages | [`adsb/protocol/feed_messages.hpp`](include/adsb/protocol/feed_messages.hpp) | **Generated** from [`protocol/schema/feed_v1.json`](../protocol/schema/feed_v1.json); see [`protocol/feed_spec.md`](../protocol/feed_spec.md) |
| MoldUDP64 framing | [`adsb/protocol/moldudp64.hpp`](include/adsb/protocol/moldudp64.hpp) | Packet builder, bounds-checked parser, subscriber `SequenceTracker` (gap / overlap / duplicate / heartbeat / new session / malformed: seq 0 or past 2^64 − 1) |
| A/B arbiter | [`adsb/ingest/arbiter.hpp`](include/adsb/ingest/arbiter.hpp) | First copy of each frame forwarded, later copies from other lines dropped and counted, per-line contribution, win margin, relative radio clock (see *A/B line arbitration*) |
| Replay | [`adsb/replay/replay.hpp`](include/adsb/replay/replay.hpp) | Inline and two-thread pipeline replay at max or paced speed, per-stage latency histograms, SHA-256 of the output stream |
| Naive baseline | [`adsb/common/build_config.hpp`](include/adsb/common/build_config.hpp) | `-DADSB_NAIVE=ON` swaps `SpscRing` → mutex queue and the flat table → `std::unordered_map`. The pipeline code is identical. |

### Feed distribution (Workstream E, kernel UDP transport)

| Component | Header | What it is |
|---|---|---|
| Publisher | [`adsb/feed/publisher.hpp`](include/adsb/feed/publisher.hpp) | The track engine's sink. Sequences each message, packs MoldUDP64-style datagrams (immediate, or batched up to N µs), sends heartbeats when quiet, repeats end-of-session. Hands every message to the recovery thread through a lock-free SPSC log; no allocation or locks on the hot path. Includes deterministic loss injection (`LossyOut`). |
| Recovery servers | [`adsb/feed/recovery.hpp`](include/adsb/feed/recovery.hpp) | On their own thread: a ring of the last 65,536 messages for **retransmit** (unicast UDP; a header-only NAK when the range is gone) and the publisher's book for **snapshots** (TCP, non-blocking writes to up to 16 clients). The logic (`RecoveryState`) is separate from the sockets so tests drive it directly. |
| Subscriber | [`adsb/feed/subscriber.hpp`](include/adsb/feed/subscriber.hpp) | `SubscriberCore`: the recovery protocol of [`spec/FeedRecovery.tla`](../spec/FeedRecovery.tla) as code, plus sessions (publisher restarts, stale packets, late join). Buffers ahead of gaps, requests retransmits, falls back to snapshots. No sockets or clock of its own. `SubscriberClient` adds the sockets (multicast or unicast feed, request socket, blocking TCP snapshot fetch). |
| Deterministic simulation | [`adsb/feed/dst.hpp`](include/adsb/feed/dst.hpp) | The real `Publisher`, `RecoveryState` and `SubscriberCore` in one process on a simulated network and clock (§12). A discrete-event engine orders every datagram, timer, recovery-thread pass, snapshot fetch, crash and restart; one seed determines the whole run, so a failure replays exactly (`adsb-dst --seed N --trace`). Each seed draws its own world: 1–6 subscribers joining at random times with blocking (like `SubscriberClient`) or asynchronous (like the gateway) snapshot fetches; per-link loss, outage-length bursts, duplication, jitter and long delay spikes; recovery-thread stalls; ring and reply-cap sizes; failed and cut snapshots; publisher crashes and clean restarts with downtime. Checked after every step: each applied message is byte-identical to the published one, in order; the book equals the publisher's as of `expected − 1`; a subscriber is never live in an older session than one it was live in. After the faults stop: every subscriber ends the final session with the publisher's exact book (SHA-256) within 20 s simulated, or later while it keeps advancing (slow configurations, up to 200 s), failing two seconds after it stops (liveness), and no run exceeds an event budget (storms). |
| Book and snapshot stream | [`adsb/feed/book.hpp`](include/adsb/feed/book.hpp), [`adsb/feed/snapshot.hpp`](include/adsb/feed/snapshot.hpp) | The table a feed describes (ICAO → latest `TrackUpdate`) with a SHA-256 digest over its wire bytes, and the validated snapshot stream format |
| Sockets | [`adsb/feed/net.hpp`](include/adsb/feed/net.hpp) | IPv4 UDP multicast/unicast send and receive (group join, TTL 1, loopback), TCP listener |
| Shared-memory ring | [`adsb/feed/shm_ring.hpp`](include/adsb/feed/shm_ring.hpp), [`adsb/feed/shm_subscriber.hpp`](include/adsb/feed/shm_subscriber.hpp) | The same-host transport (§9.3): a single-producer, multi-consumer ring on a POSIX shared-memory object, a seqlock per 128-byte slot. The producer never waits; each consumer keeps its own cursor and detects a lap from the sequence numbers. `ShmOut` plugs into the publisher (it shares sequencing and the recovery log with UDP); `ShmSubscriber` keeps the same `FeedBook`, joins from the ring or a TCP snapshot, resyncs after a lap, and follows a restarted publisher to its new ring. A snapshot is used only if it belongs to the ring's session, the ring behind the name is still the one being read, and the ring still holds the next message; a subscriber lapped after the end with no snapshot available reports that it gave up instead of waiting forever. |
| io_uring transport | [`adsb/feed/uring_sender.hpp`](include/adsb/feed/uring_sender.hpp), [`adsb/feed/tx.hpp`](include/adsb/feed/tx.hpp) | The publisher's UDP datagrams through io_uring (§9.3), chosen with `--transport kernel\|uring\|uring-nosqpoll` on `adsb-publish` and `adsb-live`. `send()` copies into a fixed buffer pool and queues an `IORING_OP_SEND` on the registered, connected socket; with SQPOLL a kernel thread picks it up, so the hot thread makes no syscall per datagram. Every send is `MSG_DONTWAIT`: when the socket buffer is full, io_uring would otherwise park the request and let later datagrams overtake it (a unit test saw thousands of reorders that way, even on an `O_NONBLOCK` socket); now it fails with `EAGAIN`, counted, like a non-blocking `sendto()`, and retransmit recovers it. Linux with liburing (`ADSB_IO_URING=AUTO\|ON\|OFF`); elsewhere a stub. |
| AF_XDP transport | [`adsb/feed/xdp_sender.hpp`](include/adsb/feed/xdp_sender.hpp), [`adsb/feed/tx.hpp`](include/adsb/feed/tx.hpp) | The publisher's datagrams as whole Ethernet + IPv4 + UDP frames on an XSK TX ring (§9.3), `--transport xdp` on `adsb-publish` and `adsb-live` (`--xdp-mode auto\|copy\|zerocopy`, `--xdp-queue`, `--xdp-frames`, `--xdp-dst-mac`). `--interface ADDR` names the sending device and is the source IP; the destination MAC is the group's multicast MAC, `--xdp-dst-mac`, or the ARP table. Headers come from a prebuilt template with the IPv4 and UDP checksums computed per frame (checked against RFC 1071 and a known header, and by the receiving kernel in every live test). The TX ring is FIFO and an unsent descriptor stays queued for the next kick, so datagrams never overtake each other. Frames leave through the device only: no copy to subscribers on the same host (they use the shm ring). Raw `<linux/if_xdp.h>` syscalls, no libbpf/libxdp (TX needs no XDP program); `ADSB_AF_XDP=AUTO\|ON\|OFF`, Linux only. Needs `CAP_NET_RAW`. The subscriber side is the next row. |
| AF_XDP reception | [`adsb/feed/xdp_receiver.hpp`](include/adsb/feed/xdp_receiver.hpp) | The subscriber side (§9.3): an XDP program on the receiving device redirects the feed's UDP datagrams into an XSK, so they skip the kernel's IP/UDP stack. The program is about 25 eBPF instructions built in C++ (`xdp_feed_program`) and loaded with the raw `bpf()` syscall: no clang BPF target, no libbpf. It redirects Ethernet + IPv4 (no options, not a fragment) + UDP to the feed's address and port to `XSKMAP[rx queue]`, and passes everything else to the kernel, including feed frames on a queue with no socket (`bpf_redirect_map`'s fallback). Attached through a BPF link (kernel 5.9+), so it detaches when the subscriber exits or crashes; native (driver) mode if the driver supports XDP, else generic. `XdpReceiver` owns the UMEM (`--xdp-frames`, all on the fill ring), checks each frame (`udp_payload`: IPv4 header checksum, lengths, Ethernet padding; the UDP checksum is not verified, since same-host senders may leave a partial one) and returns it to the fill ring at once. `open()` refuses a device whose MTU does not fit a UMEM frame after the kernel's headroom (a redirected frame that does not fit is dropped, not passed on). `SubscriberClient` with `rx = kXdp` (`adsb-feed-cli --rx xdp --interface ADDR`, `--xdp-queue/-mode/-attach/-frames`) polls the XSK next to its kernel socket, which keeps the group membership and receives anything the program passes on; the report's `rx` line splits datagrams by path. One XSK per device queue and one XDP program per device: one AF_XDP feed handler per NIC (local consumers would read the shm ring). Needs `CAP_NET_ADMIN`, `CAP_BPF` and `CAP_NET_RAW`. |

**io_uring transport, measured** (`adsb-tx-bench`, 1,200-byte datagrams at 100 k/s on loopback, Linux 6.10 in Docker on the M2 laptop, load average 10–13: medians are stable across runs, tails are not and are not reported):

| Transport | `send()` call, p50 | send → recv, p50 | Syscalls per datagram | Cores busy (sender + receiver + SQ thread) |
|---|---|---|---|---|
| kernel `sendto()` | 1,459 ns | 1.5 µs | 1 | 2.0 |
| io_uring, SQPOLL | **208 ns** | 1.7 µs | 0 (3–5 wakeups per run) | 3.0 |
| io_uring, no SQPOLL | 1,625 ns | 1.6 µs | 1 (`io_uring_enter`) | 2.1 |

SQPOLL takes the send off the hot thread (7× cheaper there) at the price of a polling core; delivery itself is not faster on loopback (one more hop, through the kernel thread). Without SQPOLL io_uring is slightly slower than `sendto()`. Integration: `check-feed.sh` (all 15 checks) passes over both io_uring modes, and `check-overload.sh` (25) with `adsb-live --transport uring`, with 0 failed and 0 reordered sends. TX-to-wire latency needs the benchmark host's NIC and hardware timestamps (§9.4).

**AF_XDP copy mode, measured** (`adsb-tx-bench --rx-netns`, same rate and size, over a veth pair whose far end is in its own network namespace so every transport crosses the same device; Linux 6.10 in Docker on the laptop, CPUs pinned, 5 alternating rounds of 3 s; medians):

| Transport | `send()` call, p50 | send → recv, p50 |
|---|---|---|
| kernel `sendto()` | 750 ns | 1.0 µs |
| AF_XDP, copy mode | 750 ns | 1.0 µs |
| io_uring, SQPOLL | 125 ns | 1.1 µs |
| io_uring, no SQPOLL | 1,043 ns | 1.0 µs |

In copy mode AF_XDP gains nothing over `sendto()`: each kick is still a syscall, and the kernel still allocates an skb and copies the frame; only the IP/UDP layers are skipped. (A first run gave kernel 1,209 ns / 1.5 µs against AF_XDP 791 ns / 1.1 µs, but the kernel's turn overlapped a 23 ms host stall; the repeat was identical.) The plan's AF_XDP target (≥ 2× lower p99 TX) needs zero-copy, i.e. a NIC whose driver supports it, on the benchmark host. Integration: `check-feed.sh` (15 checks + 3 AF_XDP counter checks) and `check-overload.sh` (25) pass with the publisher on AF_XDP over the veth pair, with 0 invalid descriptors and 0 failed kicks.

**AF_XDP reception, measured** (`adsb-tx-bench --rx all`, same setup as above: the receiver in its own namespace, CPUs pinned, 5 alternating rounds of 2 s at 100,000 datagrams/s of 1,200 bytes; medians):

| Send → receive path | send → recv, p50 | lost |
|---|---|---|
| kernel `sendto()` → kernel `recv()` | 1.71 µs | 0 |
| kernel `sendto()` → AF_XDP | 1.13 µs | 0 |
| AF_XDP → kernel `recv()` | 1.71 µs | 989 |
| AF_XDP → AF_XDP | 1.13 µs | 0 |

Receiving through the XSK takes about a third off the median (0.6 µs: no skb through the IP/UDP layers, no socket queue, no `recv()` syscall per datagram), even in copy mode. The program attached in driver mode on veth. Losses were only ever on the kernel socket, whose buffer a container caps at about 200 KB (a first run lost 574 and 1,677 there, against 0 on AF_XDP with its 2,048-frame ring). Tails on this laptop are host stalls and not comparable. Integration: `check-feed.sh` with `FEED_RX=xdp` passes with the subscribers receiving every feed datagram through AF_XDP (32,540 and 38,199, none through the kernel) across loss recovery and a publisher restart.

To run the AF_XDP tests (Linux; `CAP_NET_ADMIN` for the veth pair, `CAP_NET_RAW` for the socket, plus `CAP_NET_ADMIN` and `CAP_BPF` for the receiving side's XDP program; in Docker add `--cap-add NET_ADMIN --sysctl net.ipv4.conf.all.accept_local=1 --sysctl net.ipv4.conf.all.rp_filter=0`, since both ends live in one namespace):

```bash
ip link add veth0 type veth peer name veth1
ip addr add 10.11.0.1/24 dev veth0 && ip addr add 10.11.0.2/24 dev veth1
ip link set veth0 up && ip link set veth1 up
ip neigh replace 10.11.0.2 lladdr "$(cat /sys/class/net/veth1/address)" dev veth0 nud permanent
ADSB_XDP_TEST=10.11.0.1,10.11.0.2 ctest --test-dir build/release -R Xdp
FEED_TRANSPORT=xdp FEED_IFACE=10.11.0.1 FEED_SUB_IFACE=10.11.0.2 scripts/check-feed.sh build/release
FEED_TRANSPORT=xdp FEED_RX=xdp FEED_IFACE=10.11.0.1 FEED_SUB_IFACE=10.11.0.2 scripts/check-feed.sh build/release
```

**Shared-memory ring, measured** (M2 laptop, not the benchmark host; no core isolation):

| Measurement | Result |
|---|---|
| Write / read one message, one thread | 2.5–4.3 ns / 1.8–3.0 ns (`adsb_bench --benchmark_filter=Shm`) |
| Ring alone, write → read on another thread (`adsb-shm-bench`), 100 k msg/s | p50 125 ns, p99 209 ns (target p99 < 500 ns). The 125 ns median is three ticks of the 24 MHz timer. Tails (p99.9 tens of µs) are the OS descheduling threads; at 10 k msg/s p99 was 750 ns (caches go cold between messages). |
| End to end, `adsb-publish --shm` → `adsb-shm-cli` (book applied), 300 aircraft at 10× | p50 125 ns, p99 3.2–3.7 µs, p99.9 11 µs. The extra over the ring alone is the publisher's other work and the subscriber's `FeedBook` (a hash map) update. |
| Integration (`scripts/check-shm.sh`) | 13/13 checks: a subscriber that keeps up (no lap, no snapshot), one that is lapped 12 times and resyncs each time, a late joiner, and a publisher restart; every book equals the publisher's |

On the [dual Xeon host](../bench/results/2026-12-20-xeon.md#shared-memory-ring),
the same ring test at 100,000 messages/s recorded p99 delays of 296 ns
on requested CPUs 1 and 2 and 919 ns on CPUs 1 and 8. The allocated CPUs
were outside the host's isolated set. The timing covers a 64-byte message
between two threads in one process.

### Overload semantics (Workstream F, README_UPDATES.md §10)

What happens when the input outruns the pipeline is defined at each boundary and tested:

| Boundary | Policy | Where |
|---|---|---|
| SDR / IQ file → demodulator (`adsb-live --iq`) | **Drop the whole block and count it** when every slot of the IQ block ring is in use (an SDR cannot be paused). The demodulator is told of the gap (`Demodulator::skip`), so frames after it keep their place on the sample clock; a frame cut by the gap is lost. Unpaced file input (`--iq-speed 0`) waits instead. | [`adsb/ingest/iq_ring.hpp`](include/adsb/ingest/iq_ring.hpp), [`iq_source.hpp`](include/adsb/ingest/iq_source.hpp); the report gives blocks and samples dropped and the ring's high-water mark |
| Live input → decode/state (`adsb-live`) | **Drop the frame and count it** when `--max-queue` frames are already waiting (default: the queue's 65,536). The ingest thread keeps reading the socket, so the upstream receiver is never pushed back. `--overload block` restores the old behavior (stop reading; the loss then happens upstream, uncounted). | `tools/adsb_live.cpp`: the one place a frame may be lost; the report gives the count and the queue's high-water mark |
| Decode/state → publish → recovery log | `adsb-live` flushes when the input queue empties, a message would exceed the datagram limit, or the batch delay expires (`--batch-us`, default 100 µs). A 1,472-byte UDP payload fits 19 full track updates, each 72 bytes plus a two-byte length, after the 20-byte header. A full recovery log makes the publisher wait and count the stall. | [Publisher](include/adsb/feed/publisher.hpp), [packet builder](include/adsb/protocol/moldudp64.hpp), [live pipeline](tools/adsb_live.cpp) |
| Publisher → kernel UDP | A full socket buffer causes a counted send failure. Subscribers can recover missing messages via retransmit or snapshot. | [Non-blocking UDP](include/adsb/feed/net.hpp) |
| Gateway → browsers | Per-client conflation and credit flow control: a slow client gets fewer, current frames. | [`gateway/`](../gateway/README.md) |
| Conflated feed (§10.2) | A second, ordinary feed (own group, session, sequence numbers, retransmit and snapshot servers) carrying only the latest state per aircraft per tick (default 10 Hz). After every tick its book equals the main feed's, by state (`FeedBook::state_digest()`). Each tick is packed into full datagrams. | [`adsb/feed/conflate.hpp`](include/adsb/feed/conflate.hpp) (the `Conflator`: one hash lookup and a 72-byte copy per update, no allocation; aircraft beyond its capacity pass through unconflated, and after any such overflow every delete is sent, since "never sent" can no longer be known), [`conflated_feed.hpp`](include/adsb/feed/conflated_feed.hpp); `--conflate GROUP:PORT` on `adsb-live` and `adsb-publish` |

Measured on the M2 laptop with `adsb-beast-serve` (below) as the load source, 3,000-aircraft traffic:

| `adsb-live` configuration | Keeps up to | Above that |
|---|---|---|
| Decode + track state, no publishing | ≥ 2 M frames/s (the load source's limit); core alone replays at 1.9–2.0 M frames/s | – |
| Publishing, one datagram per update (`--batch-us 0`, the old default) | about 300 k frames/s | old policy: queue full (~210 ms waits), load source blocked for seconds |
| Publishing, batching while busy (new default) | 1 M frames/s, queue wait p99 24 µs, max 0.4 ms, no drops | 2 M frames/s: 4.4% dropped and counted, load source on schedule |

`scripts/check-overload.sh` slows the state stage to a known cost (`--simulate-work-ns 10000`, about 90 k frames/s) and checks 0.5×, 2× and 10× saturation and a 10× burst. Loss is 0%, 50% and 90%, all at the input boundary and counted. Queue wait stays under about 30–40 ms (`--max-queue 2048`), against about 700 ms with `--overload block`. The load source stays on schedule, memory stays at about 16–18 MB at every load, dropping stops when a burst ends, and the feed's subscriber still reconstructs the publisher's book byte for byte. The old blocking policy is run for contrast: no counted loss, but the load source falls more than a second behind.

### Synthetic IQ (Workstream A, README_UPDATES.md §22.4)

For a browser-based comparison, follow the [IQ Workbench user guide](../bench/iq-gui/USER_GUIDE.md).
From the repository root, run `./start.sh` for the dashboard with replay
or `python3 bench/iq-gui/server.py` after a release build for the standalone Workbench.
Both `adsb-iqsynth` and the optional MATLAB generator write SigMF for
`adsb-demod`. The workbench scores DF17 by payload and time and can export
the decoded frames as an `.adsbrec` file for [dashboard replay](../bench/group05/README.md#iq-workbench-and-feed-replay).

[`adsb/sim/iq.hpp`](include/adsb/sim/iq.hpp) turns synthetic traffic into the complex baseband samples a 1090 MHz receiver would record. Each rendered message carries truth labels for scoring our [demodulator](#demodulator-workstream-a-readme_updatesmd-52) or another receiver.

| Effect | Model |
|---|---|
| Waveform | Mode S PPM: preamble pulses at 0, 1, 3.5, 4.5 µs, then 56 or 112 bits of 1 µs; trapezoidal pulses (rise 0.08 µs, fall 0.12 µs by default); carrier phase continuous across the message |
| Transmitter | Per aircraft: power 125–500 W, carrier offset from 1090 MHz (Gaussian, default σ 100 kHz, clamped to the ±1 MHz tolerance; optional one-sided tail, below), linear drift; per message: jitter; optional per-pulse amplitude and phase jitter (below). All of it is in the truth |
| Geometry | WGS-84 positions; free-space path loss; propagation delay; vertical dipole receive antenna (2.15 dBi at the horizon, a null overhead) or isotropic |
| Aircraft antenna (optional) | `--tx-antenna bottom` or `top` selects a mounted vertical monopole pattern. `--tx-shadow DB` sets the opposite-hemisphere loss. The default `omni` uses the original isotropic transmitter. |
| Doppler | From the range rate along the line of sight, f_rx = f_tx (1 − ṙ/c): about ±0.9 kHz at 250 m/s |
| Atmosphere | Effective-Earth radio horizon (k = 4/3; larger k models ducting), then a diffraction loss per km beyond it (default 1 dB/km), so aircraft fade out below the horizon. Gaseous absorption and rain are under 0.01 dB/km at L band and are left out |
| Terrain (optional) | `--terrain FILE` loads a local elevation grid and adds diffraction loss from the strongest obstructing ridge along each covered ray. |
| Multipath | Two-ray ground reflection over the same effective Earth as the horizon: the specular point (found by bisection), the path difference, and the divergence factor of a convex surface; \|Γ\| with phase π. Up to six fixed specular reflectors (buildings, hills) give delayed echoes, each with the Doppler of its own path and the diffraction loss of each leg beyond its horizon. A delayed copy's carrier phase comes from the LO frequency (x(t − τ)·e^(−j2π·f_LO·τ)) |
| Mode A/C (optional) | Off by default (`--modeac-rate HZ`, mean replies per airborne aircraft per second). Replies to simulated SSR radars: each of `--modeac-radars` (default 3) rotates in 4.5–12 s with a `--modeac-beam` (default 3°) beam and interrogates an aircraft in a burst while the beam passes, at the PRF that gives the asked-for rate; each interrogation is Mode C with probability `--modeac-mode-c` (default 0.5), else Mode A, and is answered with probability 0.9. Mode A replies carry the squawk (with SPI for the `--modeac-spi` share of aircraft that have ident pressed), Mode C replies the altitude in the Gillham code to the nearest 100 ft; aircraft on the ground do not reply. Pulse train per ICAO Annex 10 / DO-181: F1, then C1 A1 C2 A2 C4 A4 X B1 D1 B2 D2 B4 D4 1.45 µs apart, F2 at 20.3 µs, SPI 4.35 µs after F2, 0.45 µs pulses with the same edges, transmitter, channel and receiver as Mode S. Mode A/C draws use their own random streams: the Mode S messages and their samples do not change (only collision flags can, where a reply overlaps) |
| Collisions | Overlapping replies add; each annotation says whether it collided and how strong the strongest interferer was |
| Receiver | One crystal for LO and sample clock (`--ppm`): it shifts every frequency and stretches sample time; thermal noise from the noise figure over the sample bandwidth; DC offset; IQ gain and phase imbalance; ADC clipping and quantization (`cu8` for RTL-SDR and readsb, `cs8`, `cs16`; `cf32` unquantized). `--full-scale` sets the gain: high gain (default −70 dBm) clips nearby aircraft, low gain loses distant ones in the 8-bit quantization, as with a real dongle |

By default each output sample averages eight points over its sample period (`--oversample`), allowing arrival times and pulse edges to fall between samples. The generator accepts rates from 0.1 to 1,000 MS/s. Use the demodulator's supported range of 1.9–100 MS/s for round trips. The examples use 2.4 MS/s unless specified. Output is a [SigMF](https://sigmf.org) recording: `NAME.sigmf-data` and `NAME.sigmf-meta`. The metadata has the configuration, every transmitter (power, offset, drift: the truth for the frequency-stability study, §22.5), and one annotation per message: sample position, hex, SNR, received power, range, elevation, range rate, transmitter offset, Doppler, the frequency as it appears in the samples, collisions, and the aircraft's position.

For a mounted aircraft antenna, `--tx-power` specifies horizontal EIRP. Gain falls toward the vertical axis of the antenna, and the shadow loss ramps in over the first 5° of the blocked hemisphere. Its default of 15 dB is a scenario parameter. The direct ray, ground reflection, and each fixed reflection use their own departure angles from the aircraft. SigMF records the mount and loss in `adsb:tx_antenna` and the direct ray's gain relative to horizontal EIRP in each `adsb:tx_antenna_gain_db` annotation. This is a fixed, level-aircraft model that approximates installed monopole patterns. [Transport Canada ADS-B installation guidance](https://tc.canada.ca/en/aviation/reference-centre/advisory-circulars/advisory-circular-ac-no-500-029)

The terrain input is an Esri ASCII grid in geographic WGS-84 degrees with
metres above mean sea level as cell values. Use north-first rows and either
`xllcorner`/`yllcorner` or `xllcenter`/`yllcenter`. The CLI sets the receiver's
ground elevation from the grid, rounded to the nearest metre, and uses local
elevation for on-ground transmitters where available. A regional path is
sampled along the line between the endpoints in latitude and longitude,
including crossings of cell-centre lines, with bilinear interpolation
and the existing effective-Earth curvature.
The strongest obstruction sets the single knife-edge loss, less the loss
for the same profile over level ground. Covered legs to fixed reflectors
are evaluated independently. A ridge above the direct ray suppresses the
smooth-Earth ground bounce. The single-edge approximation uses the existing
geometric delays and is intended for controlled attenuation studies.
Keep the source raster with the recording for reproduction.
[ITU-R P.526](https://www.itu.int/rec/R-REC-P.526/en)

Paths with missing coverage or an antimeridian crossing use the original
propagation model. SigMF records `adsb:terrain_loss_db` for every
rendered direct path. A value of `null` means the profile was unavailable.
The global `adsb:terrain` counts covered and attenuated direct paths before
weak-signal filtering. Check that ridge loss converges when the grid is
refined or shifted before comparing decoders on a terrain scenario.
[Flat-versus-ridge example](../REPRODUCING.md#terrain-shadowing) ·
[Grid resolution and two ridges](../REPRODUCING.md#grid-resolution-and-two-ridges)

The output is the same bytes on every platform and for any thread count: the signal path uses [`portable_math.hpp`](include/adsb/common/portable_math.hpp) (sin, cos, log, exp and atan from + − × ÷ only, since libm results differ between platforms in the last bit), and noise is seeded per 65,536-sample chunk. `test_iq.cpp` pins a hash of a whole scenario; it is equal on macOS Clang, Linux GCC 14 and Clang 18.

**Checked against readsb** ([`scripts/check-iq.sh`](scripts/check-iq.sh), CI job `iq`). Pinned readsb v3.16.21 decodes the files, and its Beast timestamps (a 12 MHz count of samples) are matched to the truth by hex and time ([`scripts/iq-score.py`](scripts/iq-score.py)):

| Scenario (150 aircraft, 10 s, 2.4 MS/s) | Result |
|---|---|
| Clean messages at 15–30 dB SNR, `cu8` and `cs16` | 98.8% decoded; every timestamp within 0.66 samples (0.28 µs) of the truth |
| False decodes | 7–11 in 10 s, never a DF17: readsb's own, almost all DF11 replies with bit errors in the parity field, which readsb reads as an interrogator code |
| 40 ppm clock error, DC offset, 5% / 3° IQ imbalance | still ≥ 97% |
| Strong multipath (\|Γ\| 0.7, a reflector 3 dB down) | 48% decoded; 95% of readsb's extra decodes are the echoes themselves, microseconds late |
| Ground traffic within 5 km | 3/488 decoded at high gain (clipped), 483/488 at low gain |

Below 15 dB, readsb's rate falls off (about 20–50% at 10–15 dB): SNR here is peak power over the noise in the whole 2.4 MHz band. It does not include the small loss of the sample averaging at large offsets (−2.7 dB at 1 MHz offset at 2.4 MS/s; negligible at the default 100 kHz spread). Our own demodulator is scored the same way (next section).

Inputs are validated (`validate_iq_config`): every value must be finite and physical, since out-of-range ones (a full scale of −5000 dBm, say) would give infinities. A recording lasts the traffic plus `--tail`, extended so that every message, with its propagation delay and echoes, ends inside it. readsb's `--raw` output has no timestamps, and DF11 replies repeat the same hex, so a hex-only match charges a missed early copy to the last one; the scorer therefore matches by hex and time on readsb's Beast output. At rates below about 2.4 MS/s, offsets near ±1 MHz alias (the annotation's frequency edges assume the signal is in band).

```bash
./build/release/tools/adsb-iqsynth -o /tmp/scene --aircraft 150 --duration 30          # cu8, 2.4 MS/s
./build/release/tools/adsb-demod /tmp/scene.sigmf-meta --beast /tmp/scene.beast
python3 scripts/iq-score.py /tmp/scene.sigmf-meta /tmp/scene.beast

# Optional high-rate scene and a separate test of the readsb input pipe
./build/release/tools/adsb-iqsynth -o /tmp/scene12 --rate 12e6 --format cf32 --ppm 1.5 --reflector 40.06,-88.25,250,6
./build/release/tools/adsb-iqsynth --data - --no-meta | readsb --device-type ifile --ifile - --iformat UC8 --raw
```

**Keep synthetic IQ offline. Never transmit these files over the air.**

**Mode A/C truth.** Each reply is an annotation labelled `MODEA` or `MODEC` with `adsb:hex` = its 2-byte code word in readsb's layout (the payload of a Beast type '1' frame, `modes/mode_ac.hpp`: the squawk digits as hex nibbles, SPI at 0x0080, so 7700 is `7700` and 1200 with ident `1280`), `adsb:mode_ac`, `adsb:spi`, `adsb:squawk` or `adsb:modec_alt_ft`, the aircraft (`adsb:icao`), and `adsb:sample_pos` at F1's leading edge; the global `adsb:mode_ac` block holds the configuration and counts. Without `--modeac-rate` the metadata is byte-identical to before (the pinned hash in `test_iq.cpp` is unchanged). `iq-score.py` scores Mode A/C replies separately from Mode S (below).

```bash
./build/release/tools/adsb-iqsynth -o /tmp/ac --aircraft 100 --duration 20 --modeac-rate 10 --modeac-spi 0.1
```

#### Calibrated to real recordings

The default scene is cleaner than a real receiver in ways that flatter some
methods (interference cancellation cancelled ~17 dB of a synthetic reply but
~13 dB of a strong real one). Six options, all off by default (default output
and the pinned hashes are unchanged; each draws from random streams of its own,
so turning one on does not move any other draw), close the measured gaps:

| Option | Model | Measured on real captures |
|---|---|---|
| `--pulse-jitter AMP,RAD[,WANDER[,SHARE]]` | Each physical pulse (a merged 1 µs Mode S pulse counts as one; each Mode A/C pulse) gets a gain (1 + AMP·N(0,1))·e^(j·RAD·N(0,1)), independent pulse to pulse; plus, on SHARE of the aircraft, a phase random walk of WANDER rad/√µs across the reply. Same on every path | 0.06, 0.06, ~0.07, ~0.25 |
| `--tx-offset-tail SHARE,MIN,MAX` | SHARE of the aircraft transmit at an offset uniform in [MIN, MAX] Hz instead of the Gaussian one (use with `--tx-offset-sd 13.5e3`) | 0.29, 33e3, 224e3 (see "Who is in the tail") |
| `--modeac-fruit HZ[,LO,HI[,SLOPE]]` | Mode A/C replies from aircraft outside the traffic: Poisson times, random squawk or altitude, SNR density ∝ 10^(−SLOPE·dB/10) over [LO, HI] dB (SLOPE 1 = emitters spread evenly over the area, N(>P) ∝ 1/P; 0 = uniform in dB), one path | see the table below |
| `--modes-fruit HZ[,LO,HI[,SLOPE]]` | The same for Mode S replies of aircraft outside the traffic: DF0 35%, DF11 35%, DF4 15%, DF17 15%, random addresses and content, right parity. Keep HI below the decode threshold (~6 dB): aircraft a decoder can follow belong in the traffic | |
| `--pulse-shape SIGMA,WIDTH,DROOP,CHIRP[,CHIRP_US]` (+ `--pulse-shape-spread SIGMA,WIDTH,DROOP,CHIRP`) | Within-pulse shape instead of the trapezoid: each pulse is a rectangle [a, b + WIDTH] µs with Gaussian edges of sd SIGMA (erf), amplitude droop 1 − DROOP·(t − a) per µs, and a phase step CHIRP·e^(−(t − a)/CHIRP_US) rad at turn-on. With the spread, each aircraft (each fruit reply) draws its own values around these. Same on every path | 0.13, −0.05, 0.10, 0.48, 0.13 (see below) |
| `--diffuse-multipath POWER_DB,DECAY_US[,DOPPLER_HZ[,ECHOES[,MIN_DELAY_US]]]` | Every message also arrives as ECHOES (default 12) weak copies of its direct path: delays MIN_DELAY_US + exponential of mean DECAY_US (cut at 5 means), complex Gaussian gains of total power POWER_DB relative to the direct path, frequency offsets uniform in ±DOPPLER_HZ (default 800); drawn per message. The copies are rendered after the message's span (`diffuse_tail_samples`) but do not count as collisions | −15, 6.5 (calibrated, see below) |

Fruit is annotated (`adsb:fruit: true`; Mode A/C fruit has `adsb:icao` 000000)
and counted in the `adsb:mode_ac_fruit` / `adsb:mode_s_fruit` blocks. Each
rendered message holds ~0.5 KB while planning (2.5× that at peak), and its
annotation ~0.6 KB: 35,000 fruit replies per second cost ~1.3 GB of memory for
30 s. Use `--no-meta` for long calibration scenes.

**How the pulse numbers were measured.** [`scripts/iq-calib.py`](scripts/iq-calib.py)
fits the complex amplitude of every physical pulse of strong isolated DF17s
(SNR ≥ 30 dB, no other decoded frame within 150 µs, not clipped, at most 3 per
aircraft) by least squares on the known pulse positions, after removing the
frame's carrier and phase, and corrects for noise. On the Nov 30 capture (first
30 s, 36 frames from 14 aircraft): amplitude sd 0.061 (p90 over aircraft 0.10),
white phase 0.058 rad (from neighbouring pulses), amplitude lag-1 correlation
−0.05 (independent pulse to pulse). The two halves of a merged 1 µs pulse are
not independent (fitted separately they anticorrelate, −0.5: a fit artefact),
so the unit is the physical pulse. Phase wander is per transponder: most
aircraft have almost none (slow phase sd p50 0.03 rad over the reply), but
~30% wander strongly (p90 0.31 rad); in an earlier pass without the per-aircraft
cap, 29 of the 32 wandering frames came from one aircraft (one carrier offset). The Dec 14 captures
(rx1, rx2; fewer strong frames, 7–8 aircraft) agree: amplitude 0.056–0.060,
white phase 0.053–0.067 rad, 14–38% of aircraft wandering. On a synthetic scene
the same fit returns what was set (0.06, 0.06, 0.035 → 0.061, 0.063, 0.034
when every aircraft wanders) and ~0.005 without jitter. What the fit cannot
remove is the within-pulse mismatch of an ideal rectangular pulse: the
residual is −13.4 dB of the model on real replies and −27 to −30 dB on
synthetic ones at the same SNR (−34 dB at higher SNR). Only part of that is
the pulse shape: most of it is diffuse multipath (next paragraphs).

**Calibration summary** (`iq-calib.py`, 30 s each, 2.4 MS/s; real = Nov 30
capture, `rx2_20261130_192146.sc16`; synthetic = 150 aircraft around the same
receiver, `--receiver 41.8825,-87.6441 --receiver-altitude 180 --full-scale -63`,
cs16; "after" adds `--tx-offset-sd 13.5e3 --tx-offset-tail 0.29,33e3,224e3
--pulse-jitter 0.06,0.06,0.07,0.25 --modes-fruit 3000,-6,6,0 --modeac-fruit
32000,5,13,0`; "+ mix" adds `--traffic-mix real`, seed 1, measured without
the pulse fit):

| | Real | Synthetic before | Synthetic after | After + mix |
|---|---|---|---|---|
| Mode S frames/s (decoded aircraft) | 420 (99) | 654 (137) | 648 (134) | 1,767 (134) |
| DF0 / DF4 / DF5 / DF11 per decoded aircraft per s | 2.15 / 0.24 / 0.004 / 0.69 | 0 / 0.25 / 0.25 / 0.87 | same as before | 6.55 / 1.09 / 0.015 / 1.57 |
| DF16 / DF17 / DF18 / DF20 per decoded aircraft per s | 0.076 / 1.05 / 0.026 / 0.002 | 0 / 3.41 / 0 / 0 | same as before | 0.243 / 3.65 / 0.050 / 0.014 |
| DF0 / DF4 / DF5 / DF11 / DF16 / DF18 per DF17 (reception mostly cancels) | 2.06 / 0.23 / 0.004 / 0.66 / 0.073 / 0.025 | 0 / 0.07 / 0.07 / 0.26 / 0 / 0 | same as before | 1.79 / 0.30 / 0.004 / 0.43 / 0.067 / 0.014 |
| Mode A/C clean replies/s | 234 | 0 | 290 | 240 |
| Mode A/C framing pairs/s (adsb-demod) | 9,085 | 1,025 | 6,365 | 8,954 |
| Mode S preambles/s (adsb-demod) | 15,117 | 4,923 | 12,783 | 21,552 |
| Decoded SNR p10 / p50 / p90 dB | 12.1 / 20.7 / 31.3 | 17.7 / 22.4 / 30.0 | 17.2 / 21.8 / 29.7 | 16.4 / 21.5 / 31.0 |
| Carrier: main group sd, share > group + 30 kHz, tail median | 19.8 kHz, 0.31, +106 kHz | 106 kHz, 0.38 (and 0.38 below) | 17.2 kHz, 0.30, +95 kHz | 13.8 kHz, 0.28, +102 kHz |
| Mode S frames overlapping another decoded frame | 0.4% | 0.8% | 0.8% | 2.1% |
| adsb-demod gated share | 0.146 | 0.027 | 0.096 | 0.125 |
| Samples > noise + 6 / 10 / 20 dB | 0.127 / 0.060 / 0.013 | 0.072 / 0.050 / 0.027 | 0.129 / 0.066 / 0.025 | 0.193 / 0.129 / 0.056 |
| 5 µs blocks > noise + 3 dB (weak energy) | 0.218 | 0.082 | 0.279 | 0.356 |
| Pulse amplitude sd / white phase / wandering aircraft | 0.061 / 0.058 / 0.29 | 0.013 / 0.007 / 0 | 0.062 / 0.067 / 0.30 | (pulse model unchanged) |
| Pulse fit residual (shape mismatch) | −13.4 dB | −29.7 dB | −27.3 dB | |

The Dec 14 captures (higher gain: noise −33.7 dBFS) had 3,300–4,400 framing
pairs/s, 239–261 clean Mode A/C replies/s, 0.13–0.14 weak-energy blocks and
19–26% of aircraft in the carrier tail: framing-pair and gate counts depend on
the gain, so compare recordings of similar noise level. The real channel is
full of weak, unresolved energy (fruit): 97% of the framing pairs fail as
garbled, 15,000 Mode S preambles/s for 420 decoded frames, and 22% of 5 µs
blocks 3 dB over the noise, which the default scene lacks entirely. The fruit
mix above was tuned by hand on 15 s scenes; it matches the preamble rate and
the 6 and 10 dB occupancy, falls short on framing pairs (−30%) and gate
occupancy, and overshoots the weak-energy blocks. With the traffic mix the
format ratios match (per DF17: DF0 1.8 vs 2.1, DF5 and DF16 equal; DF11 is
lower, 0.43 vs 0.66, see below), but the decoded rates per aircraft are 2-3x
the real ones and the scene decodes 4x as many frames: the synthetic scene
decodes ~65% of the DF17s an average aircraft sends, the real channel ~19%
(1.05 of ~5.6 per s). That is reception, not the mix: a probe with
`--noise-figure 15 --max-range 200` (15 s) brought DF17 per aircraft to 1.9 and
DF0 to 4.0 (real 1.26 and 2.42 over the same 15 s). Still open: the weak end of
the decoded SNR distribution (which aircraft are heard how well, and so the
decoded frame rate), and the receiver's pulse shape. The fruit rates above
were tuned without the mix; with it, preambles and occupancy overshoot (lower
`--modes-fruit` when using both).

**Pulse shape and diffuse multipath.** `iq-calib.py` (on by default with the
pulse fit; `--shape` adds the shape fit, ~1 min) splits the −13 dB mismatch.
On the same strong isolated DF17s, relative to the pulse peak power:

| Nov 30, first 30 s (46 frames, 16 aircraft) | Real | Synthetic, jitter only | + `--pulse-shape 0.13,-0.05,0.10,0.48,0.13 --diffuse-multipath -15,6.5` |
|---|---|---|---|
| Pulse fit residual, ideal rectangles | −13.3 dB | −26.3 | −14.5 |
| Residual after a 5-tap filter + per-pulse gains (what cancellation can reach) | −17.0 | −28.0 | −20.0 |
| The same, filter only (no per-pulse gains) | −15.7 | −18.5 | −16.4 |
| Residual inside the frame / pulse peak | −20.9 | −32.3 | −24.0 |
| Power 0–12 µs / 12–50 µs after the last pulse | −26.3 / −33.0 | −34.9 / – | −24.7 / −33.1 |
| Background before the frame (noise) | −34 | −34 | −34 |
| `adsb-sic` cancellation p50, all donors / DF17 30–35 dB / DF17 ≥ 35 dB | 9.0 / 14.9 / 16.1 dB | 15.0 / 19.8 / 20.9 | 12.7 / 15.2 / 16.4 |
| `adsb-demod` frames (pass 1 of `adsb-sic`, 30 s) | | 19,596 | 19,086 (−2.6%) |

Synthetic = 150 aircraft, 30 s, the "after" options of the summary below without fruit (scratch
scripts, not committed). What the measurements show (hypothesis for the
mechanism, evidence for the numbers):

* **The residual is signal-proportional and fills the frame.** After a 5-tap
  filter and a free gain per pulse it stays near −21 dB of the peak, far above
  the noise (−34 dB) and nearly the same for the weaker and the stronger half
  of the frames (−19.6 / −21.2 dB), and it is the same inside pulses and in
  the gaps between them (where an ideal pulse has nothing). The Dec 14 captures agree (rx1 −20.8, rx2 −21.3 dB in frame).
* **It does not stop when the frame stops.** After the last pulse the power
  falls by ~0.9 dB/µs over ~15–20 µs (Nov 30: −19.8, −25.1, −27.5, −30.2,
  −34.1 dB at 1, 4, 8, 12, 20 µs) before it reaches the noise: an exponential
  power-delay profile. The pulse shape cannot do that; a filter of the
  receiver would be the same for every reply, but a 33-tap filter fitted to
  one frame removes only 2.4 dB more than 5 taps, and one frame's filter
  applied to another frame of the same aircraft makes the residual worse.
  So the copies change from reply to reply: scattering from many buildings
  around a downtown Chicago antenna, with Doppler between scatterers
  (diffuse multipath; my reading, not proven: an antenna with a clear view
  would show whether the tail goes away).
* **The mean pulse shape is the same on all three captures.** One shape for
  all frames, fitted with free per-pulse gains (erf edges, width error,
  droop, turn-on phase step): Nov 30 σ 0.15 µs, width −0.057 µs, droop
  0.11/µs, chirp 0.40–0.44 rad decaying in 0.10–0.12 µs; Dec 14 rx1 0.125,
  −0.040, 0.071, 0.48, 0.15; rx2 0.116, −0.060, 0.118, 0.52, 0.14. It takes
  the box residual from −13.4 to −16.4 dB (rx1 −13.8 → −15.6, rx2 −14.3 →
  −16.4): worth ~3 dB, the rest is the multipath. The defaults (0.13, −0.05,
  0.10, 0.48, 0.13) are round values of the three. Per aircraft the shape
  varies (sd ≤ 0.03 µs width, ≤ 0.12/µs droop, ≤ 0.33 rad chirp: upper
  bounds, they include fit noise), but a per-aircraft fit improves the
  residual by only 0.6 dB, so `--pulse-shape-spread` is off in the
  calibration. Part of the shape is the receiver's filter (ringing sidelobes
  of ~5% in a free-form fit), which the generator does not model separately.
* **Calibration.** The diffuse power and delay were set so that the tail
  after the frame and the cancellation of strong replies match: −18 dB /
  4.7 µs (first guess from the tail) cancelled 16.3 / 17.4 dB at DF17 30–35 /
  ≥ 35 dB; −15 dB / 4.7 µs 15.3 / 16.5 but the tail fell off too fast beyond
  5 µs; −15 dB / 6.5 µs matches both (15.2 / 16.4 vs real 14.9 / 16.1; tail
  −33.1 vs −33.0); −13 dB / 6.5 µs overshoots (14.4 / 15.5). A short cluster
  of copies (half of them with 0.5 µs mean delay) made the match worse and
  was dropped; a larger Doppler spread (3 kHz) changed the cancellation by 0.2 dB.
* **What is still different.** The residual inside the frame stays ~3 dB
  below the real one (−24 vs −21 dB) with any setting that keeps the tail
  and the strong-reply cancellation right, and weak donors still cancel
  better than real ones (all-donor p50 12.7 vs 9.0 dB: real weak replies
  also carry fruit and overlaps the scene lacks). The multipath costs the
  synthetic demodulator 2.6% of its frames. Rendering 12 copies per message
  makes the generator ~9× slower (150 aircraft × 30 s: 45 s instead of 5 s
  on 3 threads).

`iq-calib.py` prints these quantities as the `channel:` (background, residual
after filter + gains, weaker / stronger half, power by µs after the last
pulse, exponential fit over the background) and `shape:` rows. The
exponential fit over 1–12 µs (Nov 30: −17 dB, 3.2 µs) is steeper than the
rendered model's decay, because the first microseconds also hold the end of
the last pulse and the shortest copies: compare the tail rows of a real and
a synthetic file side by side rather than entering the fit directly.
Side by side (`--seconds 30 --shape`; the selection differs from the table
above, which came from a scratch script with stricter frame selection): Nov
30 vs the calibrated scene, residual after filter + gains −16.6 / −19.9 dB,
residual over peak −19.6 / −23.8 (weaker half) and −21.2 / −23.8 (stronger
half), power 8–9 / 12–13 / 20–21 µs after the last pulse −27.5 / −27.3,
−30.2 / −29.3, −34.1 / −32.5 dB (background −32.2 / −34.0), exponential fit
−17.0 dB, 3.2 µs / −15.8 dB, 4.1 µs. On the calibrated scene the shape fit
returns droop 0.106 (set 0.10) and chirp 0.47 rad (set 0.48), but σ 0.157
(set 0.13), width −0.020 (set −0.05) and chirp decay 0.18 µs (set 0.13): the
diffuse copies blur the edges in the fit. The scene's fitted values (0.157,
−0.020) are close to the real fit (0.15, −0.057), so the set values reproduce
what the fit sees, and the real fits above probably overstate the transmitted
edge width slightly. Without the models the
same scene (jitter only) gives −23.0 dB pulse residual with −19.8 / −32.6 dB
in the weaker / stronger half: some of its ≥ 28 dB frames carry an undecoded
overlap.

**Traffic mix** (`--traffic-mix real` in `adsb-synth` and `adsb-iqsynth`;
`--mix NAME=VALUE` changes one rate; off by default, and then nothing is drawn
and the output is unchanged; the SigMF metadata records it as
`adsb:traffic_mix`). Rates are per aircraft at the transmitter. Measured
received rates, per aircraft over its own time in the window (aircraft present
at least half of it), split by how well the aircraft is heard:

| Received per aircraft per s | Nov 30, strong (3) | Dec 14 rx1, strong (4) | Nov 30, top quarter (23) | Model (transmit) |
|---|---|---|---|---|
| DF17 airborne position / velocity | 1.72 / 1.70 | 1.66 / 1.67 | 1.17 / 1.11 | 2 / 2 (0.4-0.6 s) |
| DF17 ident / TC 28 / TC 29 / TC 31 | 0.17 / 0.18 / 0.66 / 0.35 | 0.16 / 0.18 / 0.67 / 0.32 | 0.12 / 0.14 / 0.45 / 0.22 | 0.2 / 0.2 / 0.8 / 0.4 |
| DF0 (ACAS short reply) | 19.1 | 20.1 | 7.0 | 10 (fleet mean, spread) |
| DF16 (ACAS long reply) | 0.68 | 0.48 | 0.27 | 0.4 (spread as DF0) |
| DF4 / DF5 | 1.42 / 0.019 | 1.45 / 0.023 | 0.86 / 0.015 | 1.5 / 0.02 |
| DF20 / DF21 | 0.028 / 0 | 0 / 0 | 0.016 / 0 | 0.02 / 0.002 |
| DF11 II 0 / other II | 1.33 / 0.36 | 1.31 / 0.80 | 0.95 / 0.93 | 1 + 0.5 / 0.6 |

"Strong" = at least 1.6 airborne positions per s decoded (≥ 80% of the 2 per s
sent); 120 s of each capture through `adsb-demod` (main defaults). Their DF17
rates are 85% of the DO-260B cadences (2, 2, 0.2, 0.2, 0.8, 0.4 per s), so the
model's DO-260B cadences are the strong rates / 0.85. DF0 and DF16 replies
answer ACAS interrogations from nearby aircraft, so their rate depends on the
traffic around each aircraft: per aircraft (≥ 1 DF17 decoded per s) the DF0 /
DF17 ratio has mean 1.9 (Nov 30), 2.9 (Dec 14 rx1) and 1.8 (dump1090-fa log,
evening hour of Nov 19), 0.24 at 23:36 (few aircraft about), and spreads from
~0 to 4x the mean between aircraft. The model takes the evening mean (1.8 x
5.6 squitters per s ≈ 10 per s) and draws a per-aircraft multiplier from the
pooled deciles of that ratio (106 aircraft; 0, 0.05, 0.17, 0.27, 0.48, 0.75,
1.05, 1.37, 1.64, 2.23, top capped at 4; mean 1). The strong aircraft (close
to the receiver, in the busiest airspace) receive 2x the mean. DF4 / DF5 /
DF16 / DF20 per DF17 agree across the three recordings (0.22-0.28, 0.002-0.004,
0.06-0.07, 0.002-0.008). Content: DF0 CC = 1 on 99%; RI 3 on 77%, 2 on 12%, 0
on 3% and an airspeed class (8-14, acquisition replies) on 7%, so the model
gives each aircraft RI 3 / 2 / 0 (0.84 / 0.13 / 0.03) and 7% of replies the
airspeed class; SL follows altitude (TCAS II levels 2-7); the MV of 99.6% of
DF16 replies is an airborne position (TC 11: the hybrid-surveillance read of
register 0,5), which the model copies from the last position squitter; DF20 MB
is BDS 1,0 (~45%), BDS 2,0 (~25%) or empty. ADS-R (DF18 CF 6): 7 of 94
addresses on Nov 30 (2.4 frames/s), 6 of 146 in the dump1090-fa log (3.2/s),
almost none on Dec 14 rx1 (rx2 heard 14: antenna-dependent); model 4% of
aircraft, position and velocity ~1 Hz. DF11 is the one format the mix does
not reproduce per DF17 (0.43 vs 0.66 on all aircraft): the 56-bit replies of
weak aircraft decode more often than their 112-bit squitters, which the
strong-aircraft rates do not see. Assumed, not measured: ground aircraft get
0.2x the ACAS rate (`ground-acas`), ADS-R is transmitted from the aircraft's
position (really a ground station's), DF5/DF21/DF20 content beyond the
fields above. With the mix the engine sees many identical DF0 replies (same
altitude): `adsb-replay` counts them as duplicates (13,882 of 1.14 M frames
for 300 aircraft over 300 s); a real reply repeats its bytes the same way while the altitude holds.

```bash
python3 scripts/iq-calib.py REAL.sc16@sc16q11 /tmp/scene.sigmf-data --seconds 30   # side by side
build/release/tools/adsb-iqsynth -o /tmp/mix --traffic-mix real --mix df0=8
```

Open model extensions include aircraft attitude, antenna diversity, measured patterns by airframe, terrain reflections, intra-message frequency chirp, the receiver's filter as its own stage (the pulse shape above lumps it with the transmitter), and the RTL-SDR's filter shape. The [MATLAB comparison](../bench/matlab/README.md) runs the MathWorks example on the same synthetic IQ and scores DF17 against SigMF truth.

### Tools and scripts

| Tool | Purpose |
|---|---|
| `build/<preset>/tools/adsb-synth` | Generate synthetic traffic: `.adsbrec`, plus optional raw Beast stream and ground-truth CSV; `--lines 2` for two receivers, `--outage L:FROM:TO` to unplug one |
| `build/<preset>/tools/adsb-iqsynth` | Synthetic 1090 MHz IQ recordings with per-message truth (SigMF): see *Synthetic IQ* above |
| `build/<preset>/tools/adsb-demod` | Demodulate an IQ recording (SigMF, raw file or stdin) into Mode S frames as Beast binary or text. See [Demodulator](#demodulator-workstream-a-readme_updatesmd-52). |
| `build/<preset>/tools/adsb-decode` | Inspect decoded fields and accepted positions in an `.adsbrec` file, one JSON object per record. Used in the [pyModeS comparison](../bench/crosscheck/README.md). |
| `build/<preset>/tools/adsb-carrier` | Estimate carrier frequency and track-derived Doppler for each frame in an IQ recording. Write the measurements as CSV. |
| `build/<preset>/tools/adsb-coherent` | Search a single IQ channel offline for weak replies using a known aircraft's carrier and header. The [two-channel beamforming studies](../bench/coherent/README.md) combine signals from multiple antennas. |
| `build/<preset>/tools/adsb-sic` | Offline interference cancellation: subtract decoded replies, demodulate the rest: see *Interference cancellation* below |
| `build/<preset>/tools/adsb-replay` | Replay a recording through decode + track state: counters, output hash, optional pipeline latency; `--arbitrate` merges A/B lines first |
| `build/<preset>/tools/adsb-live` | Run the pipeline on a live readsb feed (ingest → track state, optional recording, optional `--publish` to the feed), with receive → state latency and the overload counters (`--overload`, `--max-queue`); or on IQ samples through our demodulator (`--iq`: see *IQ into the live pipeline*); two receivers with `--b-port` or `--iq-b` (see *A/B line arbitration*) |
| `build/<preset>/tools/adsb-shm-cli` | Subscribe on the same host through the shared-memory ring (`--name /adsb-feed`): joins, recovers from laps and restarts, reports publish → applied latency and the book digest. Publish with `--shm NAME` on `adsb-live` or `adsb-publish` |
| `build/<preset>/tools/adsb-shm-bench` | Latency of the shared-memory ring alone: a paced writer thread and a spinning reader (`--rate`, `--cpus W,R`) |
| `build/<preset>/tools/adsb-ring-stress` | Long concurrent stress run of the SPSC ring and the shm ring (`--seconds`, `--seed`): order, exactly-once delivery, torn contents, laps. Run it on ARM; see `spec/memory-model/README.md` |
| `build/<preset>/tools/adsb-tx-bench` | The feed's UDP transports on identical histograms: kernel `sendto()` vs io_uring with and without SQPOLL vs AF_XDP (`--transport all --rounds N` alternates them; `--interface`/`--dest`/`--rx-netns` to cross a real device such as a veth pair; `--rx kernel\|xdp\|all` receives with `recv()`, AF_XDP, or both, crossed with every transport); `send()` cost, send → recv latency, busy cores, loss and reorders |
| `build/<preset>/tools/adsb-dst` | Deterministic simulation sweep: `--seeds N --start S --threads T` (`--profile deep` for larger worlds, `--time-limit` for budgets); prints totals per recovery path and a sweep hash (equal across compilers); a failure prints the seed, its world and the replay command (`--seed S --trace` prints every event) |
| `build/<preset>/tools/adsb-beast-import` | Convert a recorded Beast byte stream (a capture of dump1090-fa / readsb port 30005 written to disk) into an `.adsbrec`, timed by the frames' own 12 MHz counter: see *Importing a Beast capture* below |
| `build/<preset>/tools/adsb-beast-serve` | Serve a recording as a Beast TCP stream (like readsb's output) at a fixed rate, with optional bursts; reports whether the consumer pushed back. The load source for overload tests; `--line N` serves one receiver line (one server per line for A/B) |
| `build/<preset>/tools/adsb-publish` | Replay a recording through decode + track state and publish it as the feed, with the retransmit and snapshot servers; fault injection; prints the final book digest |
| `build/<preset>/tools/adsb-feed-cli` | Subscribe: verify sequencing, recover gaps, report counters and publish → applied latency, print the reconstructed book's digest; `--rx xdp` receives the feed through AF_XDP |
| `build/<preset>/tools/adsb-clock` | Answers clock queries on stdin with `mono_ns()`, so the Node gateway can measure latency against the publisher's clock ([gateway/](../gateway/README.md)) |
| [`scripts/check-beast-import.sh`](scripts/check-beast-import.sh) | Beast import test on `adsb-synth --beast` output: every frame, file == stdin, header fields, windows, a restarted decoder, refusals; the import replays (CI, job `determinism`) |
| [`scripts/check-feed.sh`](scripts/check-feed.sh) | Feed integration test: loss, small ring, late join, publisher restart; every subscriber's book must equal the publisher's and a plain replay's (CI) |
| [`scripts/check-shm.sh`](scripts/check-shm.sh) | Shared-memory transport test: a subscriber that keeps up, one that is lapped, a late joiner, a publisher restart; every book must equal the publisher's (CI) |
| [`scripts/check-conflate.sh`](scripts/check-conflate.sh) | Conflated feed test: subscribers that keep up, lose bursts, or join late, from `adsb-publish` and `adsb-live`; every conflated book must equal the main feed's state, and the conflated feed must send less (CI) |
| [`scripts/check-overload.sh`](scripts/check-overload.sh) | Overload test: 0.5×, 2×, 10× saturation and a burst; loss only at the input boundary and counted, bounded queueing delay, no upstream pushback, constant memory, feed still consistent (CI) |
| [`scripts/check-ab.sh`](scripts/check-ab.sh) | A/B arbitration test: replay against ground truth, outages, live from two Beast servers (decisions repeat on replay), two IQ receivers against an independent count (CI) |
| [`scripts/check-iq.sh`](scripts/check-iq.sh) | IQ generator test: determinism, formats, SigMF, and readsb decoding the files, scored against the truth (CI) |
| [`scripts/check-demod.sh`](scripts/check-demod.sh) | Compare C++ decodes with the transmitted payloads and times, plus readsb if available. |
| [`scripts/check-iq-live.sh`](scripts/check-iq-live.sh) | Exercise paced and unpaced IQ ingest, frame timing and overload. |
| [`scripts/check-carrier.sh`](scripts/check-carrier.sh) | Check frequency and Doppler estimates against generated truth. |
| [`scripts/check-sic.sh`](scripts/check-sic.sh) | Check offline interference cancellation against synthetic examples and controls. |
| [`scripts/iq-score.py`](scripts/iq-score.py) | Scores any decoder's output (Beast with timestamps, or `--raw` text) against an IQ file's truth, by SNR band and collisions |
| [`scripts/iq-calib.py`](scripts/iq-calib.py) | Channel statistics of any IQ recording (traffic by DF, Mode A/C fruit, SNR, carrier spread, overlap, occupancy, per-pulse jitter, pulse shape, residual and tail after strong replies), side by side, to calibrate `adsb-iqsynth` against real captures |
| [`scripts/check-host.sh`](scripts/check-host.sh) | Report a machine's low-latency capabilities (NIC timestamps, AF_XDP, RDT, isolation, ...) |
| [`scripts/tune-host.sh`](scripts/tune-host.sh) | Put a Linux benchmark host into a reproducible tuned state (dry-run by default), and revert it |
| [`scripts/check-determinism.sh`](scripts/check-determinism.sh) | Prove the determinism contract: identical output across speeds, threading, and optimized vs naive builds |

## Build and test

The [presets](CMakePresets.json) require CMake 3.25 or later. For prerequisites
and platform notes, see [setup](../SETUP.md#2-install-prerequisites).
Start at the repository root.

```bash
cd core
cmake --preset debug && cmake --build --preset debug --parallel 4 && ctest --preset debug
```

| Preset | Purpose |
|---|---|
| `debug` | Debug build + tests + tools |
| `asan` | AddressSanitizer + UndefinedBehaviorSanitizer + tests |
| `tsan` | ThreadSanitizer + tests (SPSC ring, pipeline replay) |
| `release` | Optimized build + tests + tools |
| `naive-baseline` | Release build with mutex queues and `std::unordered_map` (+ tests, benchmarks) |
| `bench` | `-O3`, native CPU, LTO, Google Benchmark |
| `fuzz` / `fuzz-standalone` | Fuzz targets (`beast`, `decoder`, `packet`, `feed`, `demod`, `carrier`) with libFuzzer or the portable driver |

## Synthetic recovery check

This experiment isolates the effect of weak-bit repair on the same noisy
signal. It needs a C++20 compiler, CMake and Python 3. The tools-only
build skips the test and benchmark dependencies. Run from `core/`.

```bash
cmake -S . -B build/iq-check -DADSB_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build build/iq-check --parallel 4 --target adsb-iqsynth adsb-demod
tools=build/iq-check/tools
scene=build/iq-check/weak
"$tools/adsb-iqsynth" -o "$scene" --format cu8 --aircraft 150 --duration 10 \
  --tail 1 --seed 21 --noise-figure 22
"$tools/adsb-demod" "$scene.sigmf-meta" --weak-bits 0 --beast "$scene.off"
"$tools/adsb-demod" "$scene.sigmf-meta" --no-track-position-prior --beast "$scene.bits"
"$tools/adsb-demod" "$scene.sigmf-meta" --beast "$scene.default"
for mode in off bits default; do
  python3 scripts/iq-score.py "$scene.sigmf-meta" "$scene.$mode" --require 'false17<=0'
done
```

The generator scheduled 8,511 Mode S transmissions and rendered **8,036**
at 2.4 MS/s. It omitted 475 below the −15 dB cutoff. The scorer matches
exact payloads to transmission times within four samples after fitting a
constant clock offset.

| Decoder setting | All matches | DF17 matches out of 5,748 | Unmatched outputs |
|---|---:|---:|---:|
| Weak-bit repair off | 1,136 | 781 | 11 |
| Weak-bit repair with the position check disabled | 1,208 | 836 | 11 |
| Default, including the clean-track position check | 1,223 | 851 | 11 |

The default recovered **87 more messages (+7.7%)** than the first row.
The position check accounted for 15 of those matches. In all three runs,
the 11 unmatched outputs were DF11. The result applies to this synthetic
signal. On [paired field recordings](bench/POSITION_PRIOR.md) an additional
decode can remain unverified when no other channel heard it.

## Using the tools

From `core/`, build the release tools. The comparison and determinism
examples also use the naive baseline.

```bash
cmake --preset release && cmake --build --preset release --parallel 4
cmake --preset naive-baseline && cmake --build --preset naive-baseline --parallel 4
```

Run each example you need from the same directory.

```bash
# 2 minutes of traffic from 200 aircraft seen by two receivers (A/B lines)
./build/release/tools/adsb-synth -o /tmp/traffic.adsbrec --aircraft 200 --duration 120 --lines 2 --truth /tmp/truth.csv

# Replay as fast as possible: counters + output hash
./build/release/tools/adsb-replay /tmp/traffic.adsbrec

# Replay at 20x real time through the two-thread pipeline, with latency percentiles
./build/release/tools/adsb-replay /tmp/traffic.adsbrec --pipeline --speed 20

# Same recording through the naive baseline build, for a before/after comparison
./build/naive-baseline/tools/adsb-replay /tmp/traffic.adsbrec --pipeline --speed 20

# Live: connect to readsb's Beast output, track, and record (Ctrl-C to stop)
./build/release/tools/adsb-live --host 127.0.0.1 --port 30005 --record /tmp/live.adsbrec --receiver 40.0392,-88.2781

# Feed: publish a recording on multicast, with 1% injected loss; a subscriber reconstructs the book
./build/release/tools/adsb-feed-cli --feed 239.19.0.1:41900 --interface 127.0.0.1 --until-end &
./build/release/tools/adsb-publish /tmp/traffic.adsbrec --feed 239.19.0.1:41900 --interface 127.0.0.1 --speed 10 --drop-rate 0.01
#   both print the same "book digest" line

# Determinism contract (CI runs this too)
./scripts/check-determinism.sh build/release build/naive-baseline
```

At `--speed max` the reader outruns the worker, so "queue" latency mostly measures the backlog. Use a paced `--speed N` for latency numbers.

### Importing a Beast capture

[`adsb-beast-import`](tools/adsb_beast_import.cpp) turns a Beast byte stream recorded to disk (for example days of dump1090-fa output) into an `.adsbrec` that every tool above reads. The conversion ([`beast_import.hpp`](include/adsb/ingest/beast_import.hpp)) depends only on the input bytes:

- `rx_ns` comes from the frame's 12 MHz counter (exact floor of ticks × 1e9 / 12e6), so replays of an import are deterministic and two windows of one capture line up; `radio_ts` keeps the raw counter.
- The counter is unwrapped across a 48-bit wrap (exactly) and a decoder restart (any step back of more than `--reorder-ms`, default 1 s: time continues `--reset-gap-ms` after the last frame, since the outage's length is unknown). A smaller step back is reordering: the frame keeps the previous time. Forward gaps are kept and reported.
- Receiver status frames (type `'4'`) are skipped; Mode A/C and Mode S frames are kept.
- `--from H --hours H` selects a window measured from the input's first frame and stops reading at its end, so a long capture can be imported a day at a time straight from its archive. `--start` (ISO 8601 with an explicit zone) labels the header with the window's first frame's wall time; `--receiver` stores the position that local CPR decoding uses.

```bash
tar -xOzf capture.tar.gz | ./build/release/tools/adsb-beast-import - -o day2.adsbrec \
    --from 24 --hours 24 --receiver LAT,LON --source dump1090-fa --start 2026-11-19T09:36:00-06:00
./build/release/tools/adsb-replay day2.adsbrec
```

On a 5.1-day dump1090-fa capture from Chicago (M2 laptop): 171.8 M frames, about 3.15 GB of Beast, imported with no clock resets and no gap over 0.75 s; one day (34.4 M frames, 1.0 GB as `.adsbrec`) imports in 12 s from the gzip archive and replays through decode + track state in 10.5 s (3.3 M frames/s, about 8,200× real time).

**What real traffic showed: altitude spikes.** In one evening hour of that capture, 127 aircraft jumped 3,000 ft or more and back within seconds (307 jumps; e.g. 31,300 → 4,900 → 31,300 ft within a second, or an airliner parked at Midway shown airborne at 27,000 ft). Each traced case was a single Address/Parity reply (DF0/4/20) whose CRC-derived address matched a tracked aircraft; a one-bit error on a known ADS-B aircraft's reply explains none of the five checked, so the mechanism is open (multi-bit errors, overlapping replies, or aircraft without ADS-B). Synthetic traffic never produced it. The engine now applies readsb's rules (v3.16.21 `track.c`):

- an altitude from a lower source (Address/Parity < TIS-B < ADS-R < ADS-B) is ignored while the stored one is under 15 s old;
- otherwise a change of 300 ft or more must fit a climb rate (±12,500 ft/min, or the vertical rate ± 1,500 ft/min plus half its age in ms), or the message must be trusted more than the track's 0–20 reliability score (clean ADS-B is, by 20 while altitudes arrive within 2 s and 6 after; an Address/Parity reply is not); the score fades over 30 s; a rejection lowers it, and at zero the altitude is cleared and the next one taken;
- air/ground: an Address/Parity reply only reports "on ground" (VS 1, flight status 1/3; "airborne" from those replies is not taken), and is ignored while both CPR slots are under 20 s old or while the state came from a CRC-checked frame (DF11/17/18, or an airborne position) less than 120 s ago; an airborne position ends a ground state when it follows a surface position or its frame does not say "on ground" (CA 6/7 transponders never say "airborne").

Results: jumps in that hour 307 → 4 on 3 aircraft (the rest follow a 30 s silence, where readsb accepts them too, or come from ADS-B, which is trusted); air/ground flips 588 → 180, updates showing "on ground" above 3,000 ft 190 (140 aircraft) → 14 (6). A whole day: 7.28 M → 6.01 M updates (most of the difference was altitude dithering between an aircraft's DF17 and reply values, 25 ft apart: flip-flops in the hour 15.3 k → 5.6 k), 13.9 M reply altitudes ignored behind fresh ADS-B, 1,147 rejected, 230 cleared; replay 3.3 → 3.7 M frames/s. `adsb-replay --no-altitude-check` restores the old behaviour for comparison. Known difference: an aircraft whose ADS-B is received rarely but whose replies arrive often now gets altitude updates less often (as in readsb). Not ported: readsb's check of a track's first altitude (there is none: an airliner parked at Midway shows 27,000 ft for ~6 s until replies clear it), its 50,175 ft Gillham rule, its ground→air speed rule, and separate baro/GNSS altitudes. Over the whole day 146 aircraft still have updates "on ground" above 3,000 ft (6,952 updates); the two traced both sat at an airport and flew that day (transitions; not analysed further).

### Demodulator (Workstream A, README_UPDATES.md §5.2)

[`adsb/demod/demod.hpp`](include/adsb/demod/demod.hpp) turns complex baseband samples into CRC-checked Mode S frames, at rates from 1.9 to 100 MS/s, in `cu8`, `cs8`, `cs16`, `sc16q11` (12-bit values in 16 bits, as Pluto/bladeRF-style radios and readsb's SC16Q11 write; it only sets the signal level's full scale) or `cf32`. The main detector compares magnitudes, so it does not need a carrier estimate. The optional coherent step uses the complex samples. The main detector processes each candidate as follows.

1. **Gate** (branch-free over a whole block, vectorized): for each of the four preamble pulses, one of the two windows that can hold it must sum to 0.9 of what the weakest accepted pulse would put there. Noise passes this a few percent of the time.
2. **Preamble**, at 5 fractional starts per sample: the mean of the four pulses must reach twice the noise floor, and each pulse 1.2 times the mean of the quiet parts. A pulse's energy is the integral of the sampled magnitude over its interval, from precomputed weights (four multiply-adds per half-bit up to 6 MS/s).
3. **Bits**: 1 if the first half-bit holds more energy than the second. At 2.4 MS/s a sample can straddle two half-bits and then counts toward both, which costs contrast. When no phase gives a valid frame, a **sequence detector** fits the pulse level and noise floor on the preamble and finds the most likely bits with a 2-state Viterbi over a model of every sample (its expected magnitude √((A·x)² + μ²), x its overlap with the pulses). This is what makes the demodulator more sensitive than readsb (below).
4. **Check**: DF17/18 need a zero CRC syndrome, DF11 a syndrome below 80 (an interrogator code; a clean reading at another phase is preferred); the Address/Parity formats (DF0/4/5/16/20/21, parity = address) need an address that a verified DF11/17/18 frame showed in the last 60 s. `--fix` corrects one wrong bit in DF11/17/18 (never in the format bits), only for an address already known; off by default, like readsb with `--no-fix`. The sequence detector's frames must pass with a clean CRC or a known address.

**Weak-bit flips** (`--weak-bits N`, default 1, 0 = off): when every phase and the sequence detector fail, up to 1 (or 2) bits from the least-certain positions in each failed phase are flipped, clearest preamble first, and the frame checked again. Flips are tried only where the preamble fits best: if a start within the next microsecond fits better, that start reads the frame (a reading one or two samples early often has a second error that no flip reaches, and would take the frame away from the start that reads it right). A flipped frame is accepted only for an address already known: DF17/18 and DF11 need a zero syndrome (for DF11, interrogator code 0: flipped DF11s with other codes were mostly code 0 with a parity bit still wrong, codes 32, 64, 18). In DF11 the last seven bits are never flipped. Enable weak-bit flips for Address/Parity explicitly with `adsb-demod --weak-bits-ap` or `adsb-live --iq-weak-bits-ap`. The option still requires a nonzero weak-bit count and a cached address. Repaired and flipped frames never make an address known, nor keep it known. US addresses are assigned in registration order, so a fleet's addresses can differ in one bit: a single wrong bit can then read as a neighbour's reply (with or without flips).

`adsb-demod --weak-pool N` (or `adsb-live --iq-weak-pool N`) searches the N least-certain positions, 2–8. The default is 8. For a two-position pool with raw margins and no track extension use `--weak-pool 2 --no-probabilistic-bits --no-track-position-prior`. One flipped bit can be tried at any selected position, and `--weak-bits 2` tries pairs. Format bits and DF11's interrogator-code bits remain excluded; the Address/Parity opt-in and known-address requirement remain in force. On three 7-second weak synthetic scenes, pool 8 recovered 410/425/562 DF17 frames versus 381/397/508 at pool 2, with zero unmatched DF17 outputs and no baseline DF17 losses. On one multipath scene the truth matches rose from 1,818 to 1,853; unmatched outputs were late copies (13 to 20). These short fixtures do not establish a real-world false-recovery rate.

**Probabilistic bits.** On failed preambles that passed the format gate, the default search estimates a log likelihood ratio for each bit from the two integrated PPM half-chip energies: `pulse_level * (first - second) / chip_variance`. The variance is measured on the preamble's quiet chips, with a signal-dependent floor for timing and propagation model error. This is a Gaussian approximation, so its probabilities are model estimates, not calibrated posterior guarantees. A previous CRC-clean DF17 identification frame from the same ICAO and type code supplies a 0.95 repeat prior for its callsign bits (40–87) for up to 30 seconds. Channel log odds and prior log odds add; the resulting flip cost ranks the bounded CRC search. No per-bit temporal prior is applied to position, velocity, address, format or parity bits; repaired frames never refresh the prior. `--no-probabilistic-bits --no-track-position-prior` (or the corresponding `adsb-live --iq-*` switches) restores margin ranking. The overlap scan still applies. In a controlled 251-message noisy replay, 148 correct frames without the prior became 153 with it, with zero wrong outputs or baseline losses. In the 104.17-second dual-receiver skyline pilot, the posterior search added 8 distinct DF17 events to the pool-8 two-receiver union, losing none. One of those eight was in the existing fused decode and none appeared in both raw receiver decodes; four additional per-receiver decodes already existed on the other raw channel and therefore do not count toward the union gain. In the existing clean-identity outputs, 1,038 successive messages of the same ICAO and type code within 30 seconds had unchanged callsign bits. The real-IQ additions are candidates, since the recording has no independent truth labels.

**Clean-track position repair.** Once two CRC-clean airborne DF17 position frames of the same ICAO establish a global even/odd CPR fix, later clean positions update a short-lived constant-velocity reference. For a damaged airborne DF17 frame of that known aircraft, the normal eight-position search still takes priority. If it fails, the extension can try one of the next eight least-certain bits or a pair from the 16-position pool, even at the default `--weak-bits 1`. A candidate is admitted only if the CRC is valid, the RF flip cost is at most 12, and a local CPR decode of the *complete repaired frame* lies within four growing uncertainty scales of the predicted position (at most 20 NM). Only clean frames refresh the track; a repaired frame cannot justify subsequent repairs. Surface CPR and position updates without a recent clean reference are excluded. `--no-track-position-prior` (or `--iq-no-track-position-prior`) disables this extension. In a controlled 302-message noisy position replay, exact truth matches rose from 183 to 218, with zero unmatched outputs or baseline losses. A separate 10-second crowded weak-signal scene (150 aircraft, seed 21) had 1,208 truth matches with the track prior disabled and 1,223 enabled; all 15 new DF17 outputs matched truth, no baseline output was lost, and total false decodes stayed at 11 (zero false DF17). The 0.5 NM initial uncertainty, 0.08 NM/s growth, and RF cutoff are conservative engineering heuristics and are **not** published or calibrated posterior parameters. The method follows reliability-ranked ADS-B repair in [Ren, Wang and Zhang (2019)](https://doi.org/10.1016/j.phycom.2019.100788) and the single-frame local CPR decode and reasonableness checks described in [Sun, *The 1090 MHz Riddle*, airborne position](https://mode-s.org/1090mhz/content/ads-b/3-airborne-position.html). [Yang, Sun and Rajan (2022)](https://research.tudelft.nl/en/publications/aircraft-trajectory-prediction-using-ads-b-data/) evaluate constant-velocity prediction on ADS-B tracks and report errors during sharp maneuvers; the short expiry and widening gate here reflect that limitation. These references support the structure, not the numerical thresholds; those need further validation on labeled RF captures.

**Experimental Kalman repair gate.** `adsb-demod --kalman-repair-nis-max N`
uses a causal horizontal position and velocity filter as an additional veto for
extended airborne DF17 repairs. It learns from CRC-clean CPR and TC19 ground
velocity. `N=0` selects the existing spatial path. The ordinary weak-bit search
keeps priority. PR #56 covers the opt-in legacy-first fallback and the default
CRC-only overlap scan. Across paired field replays, 219 of 896 fallback
additions have exact companion matches. The 677 unresolved outputs leave
the field false-repair rate open for default promotion. See the
[implementation status, capture results, and replay commands](bench/POSITION_PRIOR.md).

`adsb-demod --position-repair-trace FILE` creates a candidate and emitted-repair
CSV for cross-channel labeling. `--kalman-repair-rank` compares eligible
same-address candidates across phases. `--kalman-repair-pool 24` expands the
extended search when an innovation limit is supplied. The wider pool is the
variant that improved exact recovery in the paired replay studies.
`--kalman-repair-fallback` keeps the legacy search first and uses the
innovation limit only for candidates that require the wider pool.
After a weak-bit repair, the decoder checks the last 32 µs of the burst
for another preamble. Before the usual resume point it accepts only
full CRC matches. This preserves overlapping clean replies after both
short and long repairs. Setting `--resume-overlap 0` disables the extra
scan. Settings of 32 µs or more already cover the interval.

**Timing.** a matched filter (the expected magnitude of every sample for a trial start, correlated and normalized, so the peak does not depend on the sampling phase), climbed in 0.04 µs steps and refined with a parabola; it also gives the pulse amplitude. Scanning normally resumes 16 µs before the frame ends because the next reply may start under its tail.

**Echoes** (multipath). A reply can be garbled by its own echo, which arrives microseconds later, overlaps it and then decodes on its own: the frame is right but carries the echo's time. So for every frame the 40 µs before it are searched for its direct path (`--first-arrival US`): a start where the samples carry the pulses this frame's bits would put there. Only samples where the decoded copy has no pulse are compared (correlation coefficient ≥ 0.85, `--first-arrival-match`), so the test sees the direct path's data bits for any delay, and the copy never matches itself; another aircraft's reply has other bits and does not match. A cheap check of the preamble pulses comes first. The earliest match gives the frame its time and amplitude; `echo_delay_us` says by how much it moved. An echo delayed past the frame's end decodes as a second copy instead: a frame identical to one emitted in the last 200 µs is dropped (`--duplicate-window US`; real repeats are 0.2–5 s apart, replies to different interrogators milliseconds). readsb does neither.

The **noise floor** comes from 16-sample window means: per 1,024-sample block, the mean of the lowest quarter of its 64 window means (robust to quantization when the noise is about one ADC step, and to replies filling up to about three quarters of the time), and a position uses the smallest estimate of the 8 blocks before it. The output depends only on the samples, not on how they are split into `feed()` calls, and is the same on every platform (`test_demod.cpp` pins a hash). No allocation after construction.

**Current C++ defaults.** A release build on the seeded inputs from
[`scripts/check-demod.sh`](scripts/check-demod.sh) gave the following
payload-and-time matches. The final column includes late echoes. The
[weak-signal example](#synthetic-recovery-check) changes one decoder
setting at a time on the second recording.

| Scenario | Seed | Truth messages | Matched | Unmatched outputs |
|---|---:|---:|---:|---:|
| 150 aircraft, 10 s, cu8 | 11 | 7,942 | 6,365 | 16 |
| 150 aircraft, 10 s, 22 dB noise figure | 21 | 8,036 | 1,223 | 11 |
| 100 aircraft, 6 s, 40 ppm, DC offset and IQ imbalance | 12 | 3,024 | 2,476 | 12 |
| 100 aircraft, 6 s, strong multipath | 12 | 3,060 | 1,485 | 59 (44 late copies) |
| 60 aircraft, 3 s, 2.0 MS/s | 14 | 980 | 828 | 1 |
| 60 aircraft, 3 s, 12 MS/s | 14 | 980 | 921 | 5 |

**Earlier comparison with readsb.** The following table and echo analysis
record the original comparison on the same files using a common scorer and
readsb v3.16.21 with `--no-fix`. The counts predate the current C++ repair
defaults. For a new comparison run
`scripts/check-demod.sh build/release /path/to/readsb`.

| Scenario (10 s unless noted, 2.4 MS/s) | Truth matches, C++ / readsb | Clean at 15–30 dB SNR | False decodes |
|---|---|---|---|
| 150 aircraft, `cu8` | 6,332 / 6,257 (+1.2%) | 99.7% / 98.8% | 16 / 10, never a DF17 |
| Weak signals (noise figure 22 dB) | 1,136 / 1,029 (**+10%**) | 98.8% / 96.5% | 11 / 5 |
| 40 ppm, DC offset, 5% / 3° IQ imbalance (6 s) | 2,462 / 2,391 | 99.5% / 97.8% | 12 / 10 |
| Strong multipath (\|Γ\| 0.7, reflector 3 dB down; 6 s) | 1,437 / 1,134 (+27%) | 55% / 46% | 56 / 88, of which 41 are echoes |
| 2.0 MS/s (readsb's file input is 2.4 MS/s only; 3 s) | 819 | 92% (blind phase, below) | 1 |
| 12 MS/s (3 s) | 921 | | 5 |

For the current 2.4 MS/s busy scene, the maximum absolute timing error among matched frames was 0.126 samples after clock alignment. The multipath test reached 3.921 samples, close to the four-sample matching tolerance.

**Echoes** (`check-demod.sh`, section *echoes*; `test_demod.cpp`): on the multipath file, 87 frames decoded from their echo move to the direct path, all to the right time. Late copies drop from 114 to 41 and matched messages rise from 1,364 to 1,437, with the same frames decoded. Most of the 41 left are echoes under 4 µs, where the decoded copy's pulses cover most of the direct path's samples. With a reflector about 20 km out, 1 dB down, echoes arrive 20–200 µs late, mostly after the frame has ended. There 989 copies are dropped: every one was a false decode and no real message is lost (false decodes 1,424 → 435). Most of the 435 left are echoes 100–200 µs late whose direct path did not decode; a wider `--first-arrival` window finds some of them but costs search time on every frame. In busy airspace without echoes (and in the test with 400 overlapping replies from different aircraft) no frame is moved. At 2.0 MS/s about 30% of echo-decoded frames are moved: the correlation there is lower (a half-bit is one sample), and the threshold is kept for the other rates' sake. The search costs about 5–8% on a busy file at 2.4 MS/s (it tries only starts where the step-1 gate opened). readsb's own counts vary by about 0.5% from run to run on the same file; ours do not. The false decodes are, like readsb's, DF11 replies with a wrong bit in the last seven parity bits (they read as an interrogator code; the address is right). Our extra ones come from decoding more weak replies. On its own pulse model (`test_demod.cpp`, 400 frames, noise σ 0.01 per component), the half-bit comparison decodes 64% at amplitude 0.06 and the sequence detector 88%; at 0.10 both are at 99–100%.

At **2.0 MS/s** a half-bit is exactly one sample, and a frame that starts at a sample centre puts half of every pulse into each of two samples, so the half-bit comparison cannot read it (dump1090's 2 MS/s demodulator has the same blind phase). The sequence detector reads such frames when the signal is strong; in noise some are lost. Use 2.4 MS/s.

**Real IQ** (the professor's capture, 2026-11-30, a 2.4 MS/s SC16Q11 recording 13.5 min long near the Loop; first minute, compared with readsb v3.16.21 run natively on the same samples, frames matched by address and time). Without flips we decode 25,070 frames and readsb 23,191 with `--no-fix` (+8.1%); 962 frames only readsb found. They are not weak (median SNR 16 dB) and lowering our thresholds recovers fewer than 60: for 804 our preamble passes but every phase reads at least one bit wrong (657 exactly one), and readsb's slicers, on a start grid 0.1 sample off ours, read some of them right (and miss others we read). With one flip and pool 2 (the former default), DF11/17/18 only gives 25,362 frames (+1.2%: 215 DF17, 76 DF11, 1 DF18) and loses none; two flips give 25,680 (+2.4%, one DF11 lost). Address/Parity flips are opt-in (`--weak-bits-ap`): a reply with a wrong parity bit can read as a neighbour whose address differs in that bit, which the track engine cannot tell from a clean reply (a teammate's test: 300 noisy DF4s of an unknown aircraft next to a known one a bit away, 14 assigned wrongly without flips, 22 with them). With them enabled, one weak-bit flip gives 25,925 frames (+3.4%, 726 left only in readsb's), two give 26,771 (+6.8%, 628 left), at a few percent more CPU; every frame of the plain reading is still there with one flip (one DF11 is lost with two). Checked against an oracle: an Address/Parity reply's altitude against the same aircraft's ADS-B altitude within 30 s. Without flips 98% are within 500 ft; of the 562 Address/Parity frames one flip adds, 93.2% are, 4 are 500–2,000 ft off and none further (the rest have no ADS-B altitude nearby); with two flips 1 of 1,085 is more than 2,000 ft off. On the generator's weak-signal file (check-demod) one flip and pool 2 adds 30 matched messages (+2.6%); with Address/Parity flips enabled one flip adds 32 and two add 61, with no new false decode. An independent review of the first version found that a flip one sample before the true start could take a frame from the start that reads it right, sometimes with a wrong interrogator code; the best-fit rule and the code-0 rule came from that (they cost about a quarter of the first version's +4.9%). With `--fix`, 9 single-frame addresses readsb never saw appeared before repairs needed a known address. The signal byte (Beast) for `sc16q11` is now about 2.3 dB above readsb's RSSI; read as `cs16` it was 24 dB low. Frames the demodulator repaired or flipped reach the track engine marked (record flags), so the engine treats them like frames it repaired itself: they never start or confirm a track, and their altitude is not trusted. On minute 1 this changes nothing (302 flagged frames with pool 2, 1,968 with `--fix` and pool 2, all for confirmed tracks, identical output with and without the flags), because the demodulator already only repairs or flips frames from recently seen addresses; the flags make the engine's own rules apply as well. `adsb-decode` and `adsb-carrier` honour them too. Limits: Beast has no field for them, so `adsb-beast-serve` of a recording drops them; and with two lines the arbiter keeps the first copy of a frame, so a flagged copy from one line hides a clean copy of the same bytes from the other.

**Full capture cross-check.** Using exact payloads and aligned timestamps, C++ revision `b60ebe1` matched 321,722 of readsb's 335,768 frames (95.82%) and 76,877 of its 78,113 DF17 frames (98.42%) across the 13.5-minute recording. These are overlap rates relative to readsb. The 39,632 C++-only frames have no independent truth labels. See the [comparison procedure and window results](../REPRODUCING.md#november-30-real-iq-results).

**Earlier SIMD benchmark** (one thread on an M2 laptop, five alternating rounds, medians). Two rounds of work, each with byte-identical output: first removing waste found by profiling each stage, then four-wide SIMD (NEON on ARM64, SSE2 on x86-64, through the GCC/Clang vector extension):

| Recording | First version | After profiling | With SIMD | Real time |
|---|---|---|---|---|
| 150 aircraft, 40 s, 2.4 MS/s | 24.4 ns/sample | 8.68 ns | 6.07 ns | 69× |
| Weak signals (noise figure 22 dB) | 21.7 | 7.66 | 5.23 | 80× |
| 200 aircraft, 6 MS/s | 18.7 | 7.62 | 6.02 | 28× |
| 400 aircraft, 2.0 MS/s, strong reflector | 75.1 | 31.2 | 21.1 | 24× |

The first column was measured on a busier laptop than the other two, so it overstates the first round's gain; the last two columns were measured side by side: the SIMD round is 1.27–1.48 times faster.

First round:
- the scan jumps over positions the gate closed (`memchr` over the gate bytes) instead of visiting all of them;
- the gate's window sums have a fixed width, and the larger of each pulse's two windows is taken once per position;
- noise-floor windows are summed straight from the buffer;
- the sequence detector runs one Viterbi pass for both frame lengths (the path through the first 56 bits does not depend on the rest);
- the timing climb reuses evaluations.

SIMD round:
- chips four at a time: the four products of each chip in one vector, then a 4×4 transpose so that each lane adds them in the scalar order, ((p0 + p1) + p2) + p3; the four pulses of a phase in one call, the twelve quiet chips in three; a frame's bit margin is added up only once it passes;
- the sequence detector computes a sample's four squared errors (one per pulse pattern) as one vector with a vector square root, looks up which error each hypothesis takes in a table instead of a switch, and keeps the survivor paths as bit registers instead of tracing back through the decisions;
- noise windows four at a time (transposed, each lane summing its 16 samples in order), and the lowest quarter by insertion instead of `nth_element` plus `sort` (that selection alone was 0.8 µs per 1,024-sample block);
- the timing template takes a fixed number of samples per chip, adding +0.0 where the old loop stopped (the template is never −0.0, so that changes nothing): the old variable trip count was mispredicted about once per chip.

Every output field is byte-identical to the version before each round: the four recordings above and 29 more runs (2.0, 3, 8 and 12 MS/s, cs16, `--fix`, `--no-sequence`, 1 to 8 phases, every magnitude method) compared byte for byte against the previous build; two pinned hashes in `test_demod.cpp` that print every float field in `%a` (exact bits) plus the counts of the decisions on the way, one of them on weak signals where the sequence detector decides many frames; the pins match on macOS Clang and on Linux GCC 14 and Clang 18, ARM64 and x86-64. Independent reviews checked each claim. The first round's review caught two changes that were not identical (one moved the noise floor's rounding, one lost a real overlapping reply); both were reverted. The second round's review compared every frame field, in `%a`, on 15 more rates from 1.9 to 100 MS/s, random block sizes, gaps and truncated files, and found no difference. It also checked 2.6e10 cases of the fixed per-chip sample count. Its one finding was NaN passed straight to `feed_magnitudes()`, which now counts as silence as it does in `feed()`. Rejected because they were slower: keeping the template's shared sample in a register, gathering the detector's errors ahead of the recursion, a fixed number of sample slots per bit, and stopping the quiet sum early (their branches mispredict).

readsb decodes the same 40 s recording at 5.35 ns per sample on this laptop (process time in Docker's Linux VM). The earlier SIMD build decoded more frames and narrowed readsb's speed advantage from 1.8× to about 1.13×. That build's profile, measured before Viterbi transition-cost vectorization, attributed 26% to preamble checks, 27% to the sequence detector, 18% to timing, 10% to bit reading and checks, 10% to the noise floor, 6% to the gate, and 4% to magnitudes. Magnitudes alone: exact `sqrt` 0.42 ns per sample (vectorized), the classic 64K-entry, 128 KB lookup table 0.78 ns (it does not fit in L1, §5.2), alpha-max-beta-min 0.47 ns (`bench_demod.cpp`).

The sequence detector now stores pulse overlaps in Viterbi transition order. It computes and accumulates all four transition costs in SIMD, keeping each lane's sample order and removing the indexed error lookups and scratch buffer.

On an AMD EPYC 9V74 VM (GCC 14.2, Release with `-march=x86-64-v3`, one pinned thread, median of seven alternating runs), the busy 2.4 MS/s scene went from 10.53 to 10.04 ns/sample, the weak scene from 8.84 to 8.24, and the 2.0 MS/s multipath scene from 33.25 to 31.27. The 6 MS/s scene was essentially flat (8.50 to 8.47). The default SSE2 build showed a 6.9–9.1% reduction in time per sample on the first three scenes and was essentially flat at 6 MS/s (median of five alternating runs). Beast output and decoder counts matched on all four recordings in both builds.

The plan's target of 10 cycles per sample on AVX2 still needs a hardware-counter measurement. The sequence detector accumulates sample costs in order, and each bit depends on the previous bit's winning paths. A cheaper second-stage test would change which frames the decoder accepts. Two tail shortcuts were rejected because they lost frames. Reading only the clearest phase lost 8 of 25,035 frames, and skipping the detector lost one overlapping reply.

```bash
./build/release/tools/adsb-demod /tmp/scene.sigmf-meta --beast /tmp/scene.beast      # SigMF: format and rate from the metadata
./build/release/tools/adsb-iqsynth --data - --no-meta | ./build/release/tools/adsb-demod - --format cu8 --raw -
python3 scripts/iq-score.py /tmp/scene.sigmf-meta /tmp/scene.beast
```

#### Carrier-aided step (opt-in, `--coherent L`)

`adsb-demod --coherent L` (or `adsb-live --iq-coherent L`), off by default, runs the offline [`adsb-coherent`](#carrier-aided-detection-experiment-adsb-coherent) search inside the streaming demodulator, using the same core (`include/adsb/demod/coherent.hpp`). With the option off, every output is byte-identical to the demodulator without it: the pinned hashes and 26,079 frames of the Nov 30 minute compared byte for byte.

- **Aircraft table** (fixed size, `DemodConfig::coherent_max_aircraft` 256, least recently heard replaced; nothing allocated after construction): every clean DF17 frame, and DF11 with an interrogator code, adds a carrier estimate (`CarrierEstimator`, coherence > 0.6); an aircraft's carrier is the median of its last 9 estimates, all from earlier frames (causal, unlike the offline tool's nearest estimates in time). Its headers use the CA value and interrogator codes it sent (a code counts after two DF11).
- **Candidates**: a failed preamble where the sequence detector ran, at its phase; `--coherent-loose` also tries gated positions whose preamble failed (pulses ≥ 1.3× noise and quiet parts). An aircraft is searched with ≥ 3 estimates and a frame in the last 5 s.
- **Acceptance**: the offline levels (0 strict, 1 with up to 2 Chase flips of the 6 least reliable bits; 2 and 3 force the header), only for that aircraft's address. `L` is the highest level accepted. Noise power comes from the magnitude noise floor (4/π·noise², unbiased for Rayleigh noise).
- **Output**: a frame found is held until the scan passes it by 5 samples; a frame the magnitude path finds within 3 samples replaces it. Scanning goes on under a held frame, so no magnitude-path frame is lost (0 on both real minutes). Frame times stay in order and the duplicate window applies. Coherent frames carry `DemodFrame::coherent_level`, never add an aircraft, and are recorded with the repaired flag (`.adsbrec` v2 bit 0), so the track engine treats them like repaired frames.

Measured (laptop, load average 4–6, other jobs running; 2026-12-19). Additions = frames not in the plain demodulator's output; shared = also added by `adsb-coherent` at the same level:

| Input | Plain | `--coherent 0` | `--coherent 1` | `--coherent 0 --coherent-loose` | Control (`--coherent 3 --coherent-control`, + loose) |
|---|---|---|---|---|---|
| Nov 30, minute 1 | 26,079 | +1,346 (5.2%; 1,297 shared, offline +1,968) | +3,228 (12.4%; 3,076 shared, offline +4,933) | +1,522 (1,433 shared) | 1 (level 2); loose 4 (levels 2–3) |
| Dec 14 rx1, minute 1 | 24,307 | +723 (690 shared, offline +962) | +1,693 (1,603 shared, offline +2,382) | +812 (763 shared) | 2 (level 3); loose 6 (1 at level 2) |
| Synthetic busy (150 aircraft, 10 s, cs16, seed 11), matched | 6,363 | 6,435 | 6,508 | 6,464 | 0 accepted |
| Synthetic weak (noise figure 22, seed 21) | 1,223 | 1,238 | 1,328 | 1,244 | 0 |
| Synthetic weak (noise figure 15) | 4,672 | 4,750 | 5,055 | 4,775 | 0 |

On the synthetic scenes every coherent frame matches the truth and false decodes stay the same (14, 13, 41). The control searches with unused addresses, so each acceptance is false: none at levels 0–1. The step finds about two thirds of the offline additions: of the offline level-0 additions it misses on Nov 30 with `--coherent-loose`, about a third belong to aircraft with fewer than 3 earlier clean frames (the causal carrier), and some come more than 5 s after the aircraft's last clean frame. Speed (Nov 30 minute, one thread, 6 alternating rounds): off 30.0–31.0 ns/sample vs 29.7–30.7 for the build without the step (+0.8% instructions retired over the first 12 s); level 0 or 1 about 102–105 ns/sample, loose about 377 (most of it in the coherent header screen). `adsb-live --iq … --iq-coherent 1` at real time on that minute dropped no block (8,790 of 8,790, ring high water 6 of 16). Not measured on Linux (CI builds and tests it).

**With `--modeac`.** The Mode A/C scan runs after the Mode S scan, so the Mode S frames with both options are byte-identical to `--coherent L` alone, and the coherent step's aircraft table never sees a Mode A/C reply (only Mode S frames of 7 or 14 bytes give carrier estimates). The replies are those of `--modeac` alone except the ones a coherent frame overlaps: like any decoded Mode S frame, it excludes the replies it overlaps (1 µs before F1 to the end of SPI). Measured with levels 1 and 0, every other frame identical, in time order, no Mode S copies: synthetic busy cs16 (100 aircraft, 10 s, 10 replies/s each) 3 of 7,734 replies excluded (all three correct codes: the exclusion cost them); Nov 30 first minute 3 of 13,739 at level 1 (1 at level 0); Dec 14 rx1 first minute 1 of 14,351 at level 1 (0 at level 0). In all four real cases the coherent frame starts 0.3 µs before to 1.9 µs after the reply's F2, so its preamble lies on F2 and the slots after it; one of the excluded codes has SPI set (`1080`), where the fourth preamble pulse falls on the SPI slot, so that reply's SPI was probably the Mode S pulse. A held coherent frame is emitted before the Mode A/C scan reaches the positions it overlaps (it starts at most 0.5 samples before the candidate position, and Mode A/C waits more than a reply plus the overlap margin behind the Mode S scan), so the output does not depend on block size (checked at 65,536, 4,096, 1,500 and 333 samples, with and without `--coherent-loose`; `adsb-live --iq-block 1500 / 333` records the same frames). Speed, Nov 30 first 20 s, one thread, load average 18–33 (3 alternating rounds, medians): off 61, `--modeac` 64, `--coherent 1` 177, both 174 ns/sample.

#### Mode A/C replies

Optional (`DemodConfig::mode_ac`, `adsb-demod --modeac`, `adsb-live --iq-modeac`; off by default, and then nothing changes). It runs after the Mode S scan over the same magnitudes and noise floor ([`src/demod/mode_ac.cpp`](src/demod/mode_ac.cpp)), at 4 fractional starts per sample:

1. **Gate** (vectorized): windows that hold all of F1 and F2 must both reach 0.8 of what a pulse at 3 times the noise floor gives, and those of X and slot 15 (always empty) must stay under 3/4 of their mean: inside Mode S traffic X nearly always holds chip energy.
2. **Mode S first**: a reply that would overlap a decoded Mode S frame (from 1 µs before F1 to the end of SPI) is skipped; Mode S has a CRC, Mode A/C none. Replies within 27 µs of the Mode S scan's end wait for the next call, so every Mode S frame that could overlap them is known.
3. **Framing**: the mean magnitude over each framing pulse (exact sample overlap) must reach 3 times the noise floor (`ac_min_signal_ratio`, about 9.5 dB), and their amplitudes must agree within a factor of 2.
4. **Slots**: a slot's level, as a share x of the way from the noise floor to what a pulse of the framing amplitude gives *in that slot* (at 2.4 MS/s a 0.45 µs pulse covers one sample or splits across two, and 1.45 µs is not a whole number of samples, so the expected level differs from slot to slot: each window has its own gain), is a pulse above 0.63 and empty below 0.37 (`ac_decision_band` 0.13). Uncertain (in between) or too strong (x > 1.6, another reply on top) rejects the reply as garbled, and so does a pulse in X or in the empty slots after F2 (15, 16, 18, 19: the ones readsb checks).
5. **Gaps**: every gap between the reply's pulses up to its last one (F2 or SPI), and the 0.5 µs ending 0.5 µs before F1, must hold less than 0.2 of the amplitude above the noise floor and what the neighbouring pulses leak into it through shared samples (computed per window). A reply offset by anything but a multiple of 1.45 µs puts its pulses there.
6. **Timing and residual**: the best phase of t and t + 1 wins; its start is refined by a hill climb on the matched filter of its whole pulse template and a parabola (the energy of fixed windows is biased toward the larger of two split samples), and the template with its least-squares amplitude must explain every sample from 0.5 µs before F1 to 0.5 µs after the last pulse to within the noise plus 0.3 pulse energies. This catches an overlapping pulse that straddles a slot's edge, which the slot and gap windows split between them at 2.4 MS/s.

Frames have `len` 2, `df` 32, the code word in `bytes[0..1]` (the same layout readsb uses, `modes/mode_ac.hpp`), and `sample_pos` at F1. Beast output is type '1' with that 2-byte payload, timestamped at F2 (20.3 µs after F1), as readsb `--modeac` and the Beast/Radarcape do; raw output is `*XXXX;`. Mode S and Mode A/C frames are returned together in time order, so a Mode S frame can come out one `feed()` call later than without Mode A/C; the Mode S frames themselves are byte-identical (checked in `test_mode_ac.cpp`, `fuzz_demod` and `check-demod.sh`). The reply cannot say whether it answered Mode A or Mode C (as for any SSR receiver); `gillham_to_feet()` reads a code word as an altitude. Overlapping replies whose pulses line up (offsets that are multiples of 1.45 µs, synchronous garble) look like one reply with both codes' pulses; where their levels differ, the too-strong and uncertain checks catch most of them.

Scored against the generator's truth (`check-demod.sh`, CI job `iq`; `iq-score.py` matches each decoded reply to a truth reply with the same code at the same time, with its own timestamp offset, and counts a reply at the time of another with a different code as a wrong code):

| Scenario | Clean 15–30 dB decoded with the right code | Wrong codes | False detections |
|---|---|---|---|
| 100 aircraft, 10 replies/s each, 20 s, 2.4 MS/s (17,596 replies) | 98.4% (15–20 dB: 94.3%, 20–30 dB: 99.7%) | 25 of 14,818 found (0.17%) | 1 (2.9 per minute) |
| 60 aircraft, 10 s, 2.4 MS/s | 98.6% | 0.14% | 6 per minute |
| 60 aircraft, 2.0 MS/s / 8 MS/s / 12 MS/s (4 s) | 95.2% / 99.4% / 99.4% | 0.24% / 0.05% / 0.05% | 0 |
| 60 s of noise only (`cu8` and `cs16`) | | | 1 per minute |

Every matched start is within 0.21 samples (0.09 µs) of the truth at 2.4 MS/s. The misses at 15–20 dB are mostly aircraft near the horizon, where the ground bounce cancels much of the direct path (the annotation's SNR is the direct path's), and at 2.0 MS/s pulses that fall across two samples (0.9 samples wide) and lose half their level. readsb's `--modeac` output is scored beside ours in `check-demod.sh` when readsb is present (report only; not compared locally yet, readsb runs in CI and on the lab machine).

Speed (one thread, M2 laptop, main and this version alternately, 5 rounds, medians; this laptop is slower today than in the table above): 150 aircraft, 40 s, Mode S only: main 10.44, Mode A/C off 10.43, on 11.65 ns/sample (+12%); the same with 10 Mode A/C replies per aircraft per second (54,346 replies): main 11.68, off 11.69, on 14.17 (+21%; the Mode S scan also costs more on that file, with Mode A/C on or off, as it examines the reply pulses as preambles).

The Mode A/C results above use generated replies. The [real IQ comparison](../REPRODUCING.md#november-30-real-iq-results) covers Mode S. Mode A/C replies are demodulated and counted as `mode_ac`. They carry no aircraft address for the track engine.

### Interference cancellation (offline, `adsb-sic`)

`adsb-sic` tests successive interference cancellation (SIC): a decoded reply is rebuilt and subtracted from the complex samples, and a second demodulator reads what is left. It runs on recordings, beside the normal demodulator; nothing in the live path changes.

```bash
build/release/tools/adsb-sic REC.sc16 --format sc16q11 --rate 2400000 \
  --primary pass1.beast --additions added.beast --beast merged.beast
```

- **Pass 1** is `adsb-demod` with the same settings (with `--no-cancel` its output is byte for byte `adsb-demod`'s, and pass 2 adds nothing: the control).
- **Donor model.** Every decoded frame is subtracted: carrier frequency from the carrier estimator, the ideal pulse train for its bits integrated over each sample, and a 5-tap complex filter fitted by least squares (amplitude, phase, fractional timing, receiver filter), refitted twice with Huber weights. `--modeac` also decodes and cancels Mode A/C replies. `--seg-us` adds a slowly varying gain; it absorbs part of a hidden reply, so it is off.
- **Pass 2** demodulates the residual. Its frames that pass 1 did not report (same bytes within 200 µs) are the additions.
- **Clipped samples** (|I| or |Q| ≥ `--clip-level`, default 0.99 of full scale) are left out of the carrier estimate and of the fit, with one threshold for both. `adsb-sic` removes no DC offset, so the estimator's own clip test sees the raw values; marking them NaN first, as `adsb-carrier` must, gives byte-identical output (checked on the first 60 s of the December 14 Pluto+ capture, which clips on strong bursts: 13,904 of 288 M I/Q values at ±2047/2048). Letting the clipped samples into the carrier estimate instead moves 781 of 24,301 donor frequencies (median 57 Hz, at most 511 Hz) and their cancellation by at most 0.44 dB (67 donors by more than 0.05 dB), and changes the cancellation percentiles and the additions not at all (74 either way). Levels are those of the sample format scaled to ±1; cf32 is read as it is, so a cf32 file at another scale (say ±1000) would have every pulse "clipped" and cancel nothing: a run is refused when more than a quarter of the first block's samples are at the clip level. Give such a file `--clip-level` in its own units (±1000 with `--clip-level 990` finds the same frames as the file at ±1).
- **Output.** `--beast` (pass 1 + additions), `--additions`, `--primary` are Beast files, which have no flag field: a frame whose bits were solved from the CRC looks clean there. `--recording FILE` writes the `--beast` frames as an `.adsbrec` (version 2) with the upstream flags: erasure frames are marked repaired, demodulator frames keep their own marks (single-bit repair, weak bits flipped), so the track engine trusts them as little as frames it repaired itself (they never create or confirm a track; `adsb-replay` counts them on its `upstream` line). Records are built by the same code as `adsb-live --iq`'s (`ingest::frame_record`): radio time = frame start in 12 MHz ticks, `rx_ns` = frame end on the sample clock (ns from sample 0), in `rx_ns` order.
- **`--erasures`** (optional) searches under each cancelled Mode S reply for a hidden DF17: half-chips the donor's leftover could swamp are erased, their bits solved from the CRC ([`crc_erasure.hpp`](include/adsb/modes/crc_erasure.hpp)), at most 12 per frame, and a frame is kept only for an address already seen in clean pass-1 DF17/18 frames. The cap matters more than the address rule: with up to 20 erased bits, 143 of 149 solutions on 15 s of real IQ had unknown addresses (junk the rule removed); with 12, the remaining 12 parity checks reject almost all junk themselves (0 unknown on the same 15 s; on a synthetic scene the rule set aside 7 solutions, all real aircraft). On real IQ the search adds little (3 frames in minute 1): see below.

| Input | adsb-demod | adsb-sic |
|---|---:|---:|
| Synthetic, 400 aircraft, 10 s, cs16 (truth) | 14,399 matched, 48 false | 15,612 matched (+8.4%), 51 false, 0 false DF17 |
| Synthetic, collided replies at 15–20 dB | 12.9% decoded | 43.4% |
| Real, November 30, minute 1 | 26,079 frames | +83 (0.3%; +84 with `--erasures`) |

Replies planted under decoded DF17s of the real recording ([`sic-plant.py`](scripts/sic-plant.py): 475 ideal DF17s 8–100 µs into donors of ≥ 25 dB, each a fixed level below its donor):

| Planted reply below its donor | adsb-demod | adsb-sic | `--erasures` (planted addresses given with `--known`) | with `--seg-us 8` |
|---|---:|---:|---:|---:|
| 3 dB | 0 | 59 | 63 | 25 |
| 6 dB | 0 | 214 (45%) | 221 | 96 |
| 10 dB | 0 | 62 | 63 | 28 |
| 15 dB | 0 | 0 | 0 | 1 |

In an earlier run with a different random placement, the same kind of replies planted 400 µs after their donors, in clear air, decoded 83% of the time, so the losses come from the donor, not the planted replies. On a synthetic scene, 6 dB below gives 77% (`check-sic.sh`).

**Why the real gain is small.** Subtraction removes a median 9 dB of a real donor (all donors, many weak), about 13 dB of donors at ≥ 25 dB and at most about 20 dB, whatever the model (5 to 50 taps, a learned shape per pulse phase): measured on strong isolated DF17s (at most 3 per aircraft; Nov 30 and Dec 14 agree), each pulse's amplitude varies by about 6% and its phase by about 0.06 rad, independently from pulse to pulse (lag-1 correlation about 0), and some transponders' phase also wanders slowly. That alone leaves about −21 dB, close to the best cases; why typical strong replies stop near 13 dB is not established. The generator's pulses do not vary, so synthetic scenes cancel further. A reply 10 dB below its donor is then only about 3 dB above the donor's leftover, which reaches nearly every half-chip (1.2 samples each at 2.4 MS/s), so erasing the affected bits leaves few clean ones. Cancelling the decoded Mode A/C replies (3,609 in 15 s) changed the Mode S additions from 11 to 12: the replies that hide Mode S frames there are mostly ones nobody can decode (135,359 garbled Mode A/C framing pairs in the same 15 s).

[`scripts/check-sic.sh`](scripts/check-sic.sh) (CI job `iq`, 14 checks): the control equals `adsb-demod` (cs16 and cu8); cancellation adds ≥ 4% matched messages with ≤ 3 more false decodes and no false DF17; `--erasures` adds no false DF17 and finds frames at 6 MS/s too; `--recording` holds the `--beast` frames with every erasure frame (and nothing else) flagged repaired, `adsb-replay` counts every flagged frame as changed upstream, and with `--no-cancel` the recording holds `adsb-demod`'s frames in `rx_ns` order; planted replies 6 dB down: `adsb-demod` ≤ 1%, `adsb-sic` ≥ 60%; `--modeac` cancels Mode A/C donors; cf32 at ±1000 is refused, and with `--clip-level 990` finds the same frames as at ±1; out-of-range options are refused.

### IQ into the live pipeline (README_UPDATES.md §5.1)

The supervisor's saved 1090 MHz HamGeek ADI Pluto+ capture enters this
pipeline as raw SC16Q11 at 2.4 MS/s. The source hardware and file details are in the
[capture record](../REPRODUCING.md#november-30-real-iq-results), with an
[ingest example](../SETUP.md#receiver-data). The direct RTL-SDR input below
exercises a separate `librtlsdr` source.

`adsb-live --iq FILE` runs the whole pipeline on raw samples, with our demodulator in place of readsb: IQ reader → block ring → demodulator → decode + track state → feed. [`IqSource`](include/adsb/ingest/iq_source.hpp) gives the ingest thread the same records the Beast source does.

- **Reader thread:** reads blocks of `--iq-block` samples (default 16,384 = 6.8 ms at 2.4 MS/s, an RTL-SDR's 32 KB USB transfer) from a SigMF recording, a raw file or stdin. With `--iq-speed X` (default 1) a block is released when its last sample would have arrived, so a recording behaves like a receiver. `--iq-speed 0` reads as fast as the demodulator goes.
- **Block ring.** The ring holds 16 blocks by default (`--iq-buffers`). Paced input drops and counts a block when the ring fills. Unpaced file input waits for space unless `--iq-drop` is set.
- **Frame times:** a frame's `rx_ns` is the host time its last sample arrived, from a lower envelope of block arrival times against the sample index (jitter only delays a block), never decreasing. The latency it starts covers the wait for the rest of the block, the demodulator, decode and track state. Unpaced file input has no arrival clock: its frames are timed on the sample clock from the first block, so event time (track expiry, duplicate detection) is the recording's.
- **A live RTL-SDR:** `adsb-live --iq rtlsdr` (device 0), `--iq rtlsdr:INDEX` or `--iq rtlsdr:SERIAL`, through librtlsdr ([`RtlDevice`](include/adsb/ingest/rtl_device.hpp)). The reader thread runs `rtlsdr_read_async`; its callback copies each USB transfer (`--iq-block` samples × 2 bytes, a multiple of 512; default 32 KB = 6.8 ms) into the next free ring block and stamps its arrival with the monotonic clock, or drops and counts it when the ring is full. It never waits. Frames are timed by arrival, as below. Options: `--rtl-gain DB|max|auto` (default `max`, the tuner's highest step, like readsb and dump1090-fa; a number picks the nearest supported step; `auto` is the tuner's AGC), `--rtl-freq` (default 1090e6), `--rtl-ppm`, `--rtl-agc` (the RTL2832's digital AGC), `--rtl-bias-tee`, `--rtl-usb-buffers`, and the rate from `--iq-rate` (default 2.4e6). Ctrl-C cancels the transfers and closes the device. A USB error, an unplugged dongle (librtlsdr then returns by itself) or no transfer for `--rtl-stall-s` (default 3 s) ends the run with the reason and exit status 1. The report gives the device, tuner, actual rate and gain, and the transfers dropped. Built when CMake finds librtlsdr through pkg-config (`ADSB_RTLSDR=AUTO|ON|OFF`; `sudo apt-get install -y librtlsdr-dev pkg-config`); otherwise `--iq rtlsdr` says it was built without it. On the lab machine:

  ```bash
  cmake --preset release -DADSB_RTLSDR=ON && cmake --build --preset release -j
  build/release/tools/adsb-live --iq rtlsdr:0 --rtl-gain 40 --receiver LAT,LON \
      --publish 239.19.0.1:41900 --stats-every 10
  ```

  Untested on a dongle here (none on hand): CI compiles the librtlsdr code with GCC 14 -Werror and runs its "no device" path; the rest of the path is tested with a test device that plays a file in transfers from the `read_async` thread, paced, and can fail with a USB error, vanish or stall (`--iq fake:FILE`, TESTING ONLY, with `--fake-error-after`, `--fake-unplug-after`, `--fake-stall-after`; tests in `tests/test_rtl_source.cpp`).
- **A live receiver on stdin:** `rtl_sdr -f 1090e6 -s 2.4e6 - | adsb-live --iq - --iq-format cu8 --iq-speed 0 --iq-drop` also works without librtlsdr in the build. `--iq-drop` makes unpaced input drop full blocks like a receiver, and times frames by arrival.

[`scripts/check-iq-live.sh`](scripts/check-iq-live.sh) (CI job `iq`, 19 checks), 100 aircraft on the M2 laptop:

| Check | Result |
|---|---|
| Unpaced, from a file and from stdin | Both recordings matched all 3,560 `adsb-demod` payloads in order with the current defaults (seed 31, 8 s of traffic and a 0.5 s tail). |
| Unpaced, Mode A/C and the coherent step on (`--iq-modeac --iq-coherent 1`, 1,500-sample blocks) | the recording holds exactly `adsb-demod --modeac --coherent 1`'s frames of both kinds, in order |
| Real time, published to a feed subscriber | no block lost; the subscriber's book equals the publisher's |
| Last sample → track state, 1.7 / 6.8 / 27.3 ms blocks | p50 1.2 / 5.2 / 20 ms, p99 2.1 / 9.2 / 37 ms: about half a block plus scheduling (the plan's USB transfer-size trade-off, simulated) |
| 100× real time, 4 buffers | 77% of the blocks dropped and counted; the rest decode and the pipeline carries on |
| RTL-SDR device path (test device, 4× real time) | the same frames as `adsb-demod`, 0 transfers dropped; a USB error, an unplug and a stall each exit 1 with the reason; SIGTERM stops cleanly; `--iq rtlsdr:0` without a dongle (or without librtlsdr) fails with a message |
| Repaired frames (`--iq-fix`, weak signals) | the engine is told which frames the demodulator repaired; the replay of the recording reports the same count, positions and tracks |

The block-size row is the trade-off §5.1 plans to measure on a real RTL-SDR: smaller transfers cut the latency almost in proportion, at the cost of more wake-ups. On the laptop the reader sometimes wakes milliseconds late (`max lateness` in the report), which shows in the p99.

**On real IQ** ([`scripts/iq-latency.py`](scripts/iq-latency.py); the professor's capture of 2026-11-30, first 120 s, about 430 frames/s, 3 alternating rounds, M2 laptop): from a frame's last sample to its feed datagram handed to the kernel (`--batch-us 0`), p50 1.09 / 4.56 / 16.0 ms and p99 1.98 / 8.40 / 29.5 ms for 1.7 / 6.8 / 27.3 ms blocks, the same within 0.03 ms from round to round; a local subscriber adds about 75 µs (p50). That is the model's half block plus one whole block's demodulation (32.5 ns/sample unpaced on these samples, 12.8× real time): 0.99 / 3.95 / 15.8 ms, measured 0.1–0.6 ms above it. Real noise changes little against the synthetic scene above. Every run without a dropped block gives the unpaced run's 51,354 frames, and the subscriber's book equals the publisher's. Tails are host-bound on the laptop (max 26–51 ms in runs without a stall); the lab step `iqlatency` repeats this on the benchmark host.

### Transponder frequency study (README_UPDATES.md §22.5)

How far is each aircraft's transmitter from 1090 MHz, and how much does it drift? The standard allows ±1 MHz. The pieces:

- **Per message** ([`CarrierEstimator`](include/adsb/demod/carrier.hpp)): once a message is decoded, its pulse pattern is known. Each sample gets a weight (the share of it that pulses cover) and a time (the middle of the covered part). The estimate maximizes |Σ w z e^{−j2πft}|:
  1. coarse peak of a zero-padded FFT over the whole band;
  2. a grid of 1/(4T) over two FFT bins;
  3. weighted least squares of each sample's remaining phase against time.

  The fit's residuals give a standard error (over the effective number of samples). `coherence` (1 = one clean carrier across the message) flags collisions and transmitters whose phase jumps between pulses. ADC-clipped samples are left out; `adsb-carrier` marks them before it removes the DC offset, which would otherwise move them below the clip level. A fit that moves more than two grid steps from the grid's peak is rejected.
- **Per recording** ([`adsb-carrier`](tools/adsb_carrier.cpp)): demodulates, estimates every frame, runs the frames through the track engine, and computes each message's Doppler from the aircraft's decoded position (moved forward from its last accepted fix, changed or not, with its velocity) and velocity. Output is one CSV row per frame; the centre frequency comes from the SigMF metadata. About 12–23× real time at 2.4 MS/s on one core.
- **The study** ([`carrier-study.py`](scripts/carrier-study.py)):
  - **Receiver error:** given (`--rx-ppm`, a GPS-disciplined or calibrated receiver), or estimated from the aircraft (printed with a bootstrap standard error). The default (`--rx-estimate shorth`) puts the centre of the main group of aircraft at zero offset: the shortest interval holding half of the aircraft's mean offsets locates it, then the median of every aircraft within 2.5 σ of it (σ from that interval's width). Real fleets have a one-sided tail of high transponders, which pulls a plain mean (`--rx-estimate mean`, the old default) off; see *Real capture* below.
  - **Aircraft database** (`--aircraft-db`): registration, ICAO type code, year built and owner per aircraft from the public database `scripts/fetch-aircraft-db.sh` downloads (tar1090-db; not committed: no licence stated; `SOURCE.txt` records its SHA-256), plus each aircraft's callsign (adsb-carrier's `callsign` column) and the operator from it (SWA1234 → SWA; marked unchecked when there is no registration to compare, since a registration-shaped callsign such as HBA1 would read as an airline). Every aircraft is marked above, in or below the main group of offsets, and the report groups them by operator, type code and year built.
  - **Receiver drift** (`--rx-drift BIN_S`, a receiver warming up): alternating least squares with each aircraft's own offset and drift, and one receiver value per time bin. It is measured from t = 0, so a given or estimated ppm is the LO error at the start. The population's mean drift is taken as zero. Without receiver drift the option only adds noise.
  - **Per aircraft:** offset, drift with its standard error, residual spread, and Allan deviation at 1–50 s, of the offsets and of the residuals after the drift fit.
  - **Groups:** by emitter category and by type (`--types`: a CSV, or `data/aircraft-types-by-hex.json` for the FAA class of US registrations).
  - **Ground truth:** `--truth` scores it all against the generator.

[`scripts/check-carrier.sh`](scripts/check-carrier.sh) (CI job `iq`, 17 checks), generator scenarios:

| Scenario | Result |
|---|---|
| 60 aircraft, 60 s, 2.4 MS/s cu8, receiver +12 ppm known | per message: error p50 23 Hz, p95 117 Hz; reported sigma right (\|err/σ\| p50 0.75; 0.67 = exact); Doppler error p50 0.4 Hz, p95 2.5 Hz. Per aircraft: offset error p50 6 Hz, p90 11 Hz; drift error p50 0.08 Hz/s |
| The same, receiver ppm estimated from the aircraft | main group (default) +13.3 ± 23.0 ppm, mean +28.6 ± 12.7 ppm (true +12): the generator's symmetric σ = 100 kHz scatter limits both, and on it the main-group estimate is the noisier one; differences between aircraft keep their 6 Hz |
| Offsets up to ±1 MHz (σ 500 kHz) at 2.4 MS/s | measured (largest 0.9 MHz), same per-aircraft precision |
| LO drifting 0.02 ppm/s (22 Hz/s) for 120 s | without `--rx-drift`, every drift is 22 Hz/s off; with `--rx-drift 10`: receiver drift 0.01996 ppm/s found, aircraft drifts within 0.04 Hz/s, offsets within 3 Hz of each other plus a common 10 Hz from extrapolating the receiver drift back to t = 0 |
| Transmitters within 1 kHz, receiver +50 ppm drifting 0.005 ppm/s | the ppm at t = 0 estimated from the aircraft within 0.3 ppm (a sign or timing error in the ppm would show here) |
| The same with every third aircraft moved up by 5–200 kHz (a one-sided tail) | main group: within 0.3 ppm, all 15 moved aircraft left out of the group; the mean is pulled ≥ 10 ppm off |
| Nine aircraft seen one after another by a receiver drifting −80 Hz/s; six near 0, three at +8…+12 kHz | with `--rx-drift 20`: six in a group 436 Hz wide, three above, from the drift-corrected offsets (before the drift is removed all nine look like one 30 kHz group) |
| The one-sided-tail scene with a test database giving the shifted aircraft one type code and the others another (`--aircraft-db`) | all 43 aircraft found with year and operator; the shifted type 15 of 15 above the main group, the other 28 of 28 in it |
| 6 MS/s cs16, a reflector 12 dB down, DC offset | multipath is the largest error: 92 Hz per message, and not in the reported sigma; aircraft offsets still within 15 Hz (their geometry changes) |

Findings that matter for the real study:
- **Multipath dominates:** the echo has its own Doppler and overlaps other bits. A site with few reflectors (or a directional antenna) matters more than SNR.
- **Phase coherence is assumed.** A transmitter whose phase jumps between pulses (old cavity-oscillator transponders) has coherence < 0.5 in the unit test. Such aircraft are listed as "mostly incoherent", not measured.
- **The receiver's crystal limits absolute offsets:** an RTL-SDR at 1 ppm is 1.09 kHz off. Aircraft-to-aircraft differences and drifts don't need a reference. Absolute offsets better than ~10 ppm / √(N/60) need a GPS-disciplined receiver or a known reference signal.
- `--lo-drift` on `adsb-iqsynth` (new) drifts only the LO. The sample clock's drift would shift every sample position, and the truth assumes they are fixed.

**Real capture** (the professor's, 2026-11-30: 13.5 min, SC16Q11 at 2.4 MS/s, receiver locked to a reference): the initial analysis used `--rx-ppm -0.079` from a single ATSC pilot. The grouping below used the later reported eight-station median of −0.084 ppm. See the [ATSC receiver calibration](../REPRODUCING.md#atsc-receiver-calibration) for the method and its limits. With the initial correction, 75 of 105 aircraft (≥ 100 messages) form a group at a median of +3.6 kHz (σ 13.5 kHz, drift p50 0.45 Hz/s) and 30 a tail at +33…+224 kHz (28 of them airliners, drift p50 1.24 Hz/s), none below −30 kHz. Estimated from the aircraft instead: main group +0.02 ± 1.95 ppm, mean −25.9 ± 4.3 ppm. 30 aircraft were mostly incoherent.

**Who is in the tail** (`--aircraft-db`, tar1090-db commit `f8ae9ac` of 2026-11-30, `aircraft.csv.gz` SHA-256 `71874aceee874e3bcd263a44ae794263fcd3685997c764f5b551240f1f46679f` (the pinned fetch command is in REPRODUCING.md), receiver −0.084 ppm from the professor's eight-station ATSC measurement; adsb-carrier on main f08b9cf + the callsign column, 361,354 frames): all 105 aircraft are in the database, 96 have a year built, 96 an operator from their callsign (95 checked against a different registration; 1, XAA1284, has no registration listed and sits in the main group). The main group of offsets spans −27.9…+50.7 kHz. The high-offset tail is associated with operator in this sample:

| Operator (callsign) | Aircraft | Above the main group | Offset median |
|---|---:|---:|---:|
| Southwest (SWA) | 22 | 19 | +108.5 kHz |
| Frontier (FFT) | 3 | 2 | +137.5 kHz |
| Allegiant (AAY) | 3 | 1 | +34.4 kHz |
| United (UAL) | 22 | 2 | +11.7 kHz |
| American (AAL) | 16 | 0 | +12.5 kHz |
| SkyWest (SKW) | 8 | 0 | +7.8 kHz |

The same airframe splits by operator (737 MAX 8: Southwest's in the tail, American's and Icelandair's in the main group), and no age bin stands out (newer aircraft sit slightly higher, if anything), so this sample does not support the initial age hypothesis. A shared transponder model or installation is a candidate explanation. The database has no transponder-model field. The 24 mostly incoherent aircraft also cluster by type: A321neo 7, E175 5, A321 3. One 13.5-minute capture near Midway (a Southwest base), so the fleet mix is not random.

For a real recording from an RTL-SDR at 2.4 MS/s, run the following from the repository root. Replace `LAT,LON,ALT_M` with the receiver coordinates and antenna altitude in metres. Keep the gain below clipping.

```bash
rtl_sdr -f 1090000000 -s 2400000 -g 30 -n 1440000000 capture.cu8     # 10 minutes
core/build/release/tools/adsb-carrier capture.cu8 --format cu8 --rate 2.4e6 --receiver LAT,LON,ALT_M --out messages.csv
python3 core/scripts/carrier-study.py messages.csv --rx-drift 10 --types data/aircraft-types-by-hex.json --aircraft-out aircraft.csv
```

### Carrier-aided detection (experiment, `adsb-coherent`)

An offline test of the professor's "GNSS-like" idea: a transponder's carrier is stable, and the first 32 bits of its DF17 and DF11 replies (format, CA, address) are fixed, so a reply can be detected and its bits decided coherently against that aircraft's carrier instead of by comparing magnitudes. `adsb-coherent` runs the normal demodulator (pass 1, identical to `adsb-demod`), estimates each aircraft's carrier from its clean DF17/DF11 frames (`CarrierEstimator`, median of the nearest estimates in time), then (pass 2) takes loose magnitude-preamble candidates, correlates preamble + header coherently at each nearby aircraft's carrier, decides every bit as `Re(e^-jφ (first half − second half))` with the phase from the header fit (then re-fits phase and frequency from all decided pulses) and accepts only CRC-checked frames of that aircraft. Levels: 0 strict (all bits from the signal; DF17 syndrome 0; DF11 only with an interrogator code the aircraft used twice in pass 1), 1 strict + up to 2 Chase flips among the 6 least reliable bits, 2 header forced to the aircraft's, 3 = 2 + Chase. `--control` searches with unused addresses (every acceptance is false), `--plant` plants ideal DF17s in clear air. A causal version runs inside the demodulator as an option ([*Carrier-aided step*](#carrier-aided-step-opt-in---coherent-l)).

Measured (laptop, loaded; 2026-12-19):

| Input | Pass 1 | + level 0 | + level ≤ 1 | + level ≤ 2 | False |
|---|---|---|---|---|---|
| Synthetic busy (300 aircraft, 10 s, cs16, seed 11), truth matches | 11,673 | 11,981 (+2.6%) | 12,253 (+5.0%) | 12,268 (+5.1%) | 32 → 32 at levels 0–2 (34 at 3) |
| Synthetic weak (same, noise figure 15 dB) | 7,608 | 7,988 (+5.0%) | 8,947 (+17.6%) | 9,004 (+18.3%) | 71 → 71 at levels 0–2 (72 at 3) |
| Real, Nov 30, first minute (frames) | 26,079 | +1,968 (DF17 849, DF11 1,119) | +4,933 | +5,298 | control: 0 / 0 / 1 / 7 false at levels 0 / 1 / 2 / 3 |
| Real, Dec 14 rx1, first minute | 24,307 | +962 | +2,382 | +2,532 | |

`adsb-demod --weak-bits 2` on the weak scene gives 7,962, so level 1 is not just the extra flip. Synthetic control (`--control`, weak scene): 0 false at levels 0–2, 1 at level 3 (≈ 2^-24 × Chase trials × 755 k tries, as expected). Nov 30 altitude check: of the level ≤ 2 DF17 additions with a pass-1 DF17 altitude of the same aircraft within 30 s, 637 of 642 are within 500 ft and none beyond 2,000 ft. Dec 14: an rx1 addition is confirmed when rx2 (separate channel, same clock) or the RTL-SDR has the same bytes within 50 µs: against rx2's own pass 1 + pass 2, level 0 447 of 962 (46%), level 1 478 of 1,419 (34%); against plain `adsb-demod` on rx2/RTL, 307 of 962 (32%). For scale, rx1's own pass-1 frames are confirmed by plain rx2 decoding 72% overall but only 14% in the weakest Beast signal band (0–15) and 57% in the next (16–31), so unconfirmed additions are consistent with weak real replies; the controls bound false accepts at levels 0–1 to about zero. Planted ideal DF17s in clear air on Nov 30 (300 per level, carrier = the aircraft's estimate, `--plant-search`): 50% recovery at a per-sample SNR of 12.2 dB for pass 1, 11.7 dB with level 0, 10.5 dB with level 1, 10.4 dB with level 2, 9.7 dB with level 3: a gain of about 0.5 / 1.7 / 1.8 / 2.5 dB (planted frames are ideal pulses at the exact estimated carrier: optimistic). Speed (laptop, load average 2–5, old and new runs alternated; output byte-identical to the first version at every level, on both inputs and with `--control`, `--no-df11`, `--plant`, cu8 at 2 MS/s and cs16 at 6 MS/s): one thread, pass 2 over the first 10 s of the Nov 30 capture 15.6 → 5.9 s (0.59 core-seconds per second of signal; pass 1 adds 0.04) and over the first 3 s of the synthetic busy scene 21.7 → 6.8 s (2.3 core-seconds per second); four threads over the first real minute 36–37 → 12.7–13.0 s wall (145–150 → 53–55 core-seconds). The earlier figure of 100–117 s per minute on 8 threads was taken at load average 10–30. Where the time went and what changed: the per-candidate, per-aircraft header correlation is screened in single precision, four aircraft per vector, with an aircraft's DF17 and DF11 templates sharing the preamble and address terms; a template whose single-precision result lies within its rounding bound of a threshold is re-checked in double precision (5,836 per real minute), so every decision equals the double-precision one. The start search (21 steps) is screened with prefix sums and evaluated exactly only at the steps that can still be the maximum; interval sums are computed once per decode and shared by the detection test, both bit decisions and the re-fit; Chase uses per-bit syndromes; the mixing phasors are kept per aircraft. The search core is in `include/adsb/demod/coherent.hpp`, unit-tested in `tests/test_coherent.cpp`. The tool itself stays offline.

**Continuity of the correlation test (2026-12-20).** The test |C|² ≥ ρ_min · Σw² · Σ|y|² used to count the full power of every sample an interval touched, even one touched by 1e-13 of a sample. On the 0.05-sample start grid an interval end often falls exactly on a sample boundary, so whether the boundary sample counted depended on the rounding of the start: two starts 1e-12 apart moved ρ² by 0.02–0.09 in the unit test, and the tool's output changed when its buffers started elsewhere (`--origin-pad`, a testing option: on 10 s of each real capture 1–4 of the 4 level files changed). Now a sample's power is weighted by v = min(1, overlap / 0.025) and Σw² becomes Σw²/v (so ρ² stays ≤ 1): samples covered by ≥ 0.025 count as before, the rest fade out, and both statistics are continuous in the start. Output is now independent of the buffer origin (byte-identical with `--origin-pad 777` and `65537` on both captures). Effect on the first real minutes: 0 frames lost at any level; Nov 30 +1 / +3 / +5 / +8 at levels ≤ 0 / 1 / 2 / 3, Dec 14 +0 / +1 / +4 / +10 (frames whose ρ² was just under 0.5 because a boundary sample counted); controls unchanged (Nov 30 0 / 0 / 1 / 8, Dec 14 0 / 0 / 0 / 4, cumulative); synthetic busy and weak scenes byte-identical at every level; same screen pass counts; `adsb-demod --coherent 0` and `--coherent 0 --coherent-loose` byte-identical on both minutes, `--coherent 1` +1 (Nov 30) and +2 (Dec 14) frames, controls (also loose) byte-identical; coherent off byte-identical. The single-precision screen bounds Σw²/v between Σw² and Σw² plus the largest possible fade-out terms, so it still equals the double-precision test and costs no extra vector work: instructions retired +0.6% for `adsb-coherent` (Nov 30 minute, 4 threads) and +0.7% for `adsb-demod --coherent 1`; wall time within run-to-run noise (load average 3–9). The Dec 14 confirmation counts above predate the change (one more level-1 frame). Rejected: weighting each sample's power by its overlap (v = overlap): continuous too, but ρ² rose by about 0.07 for the same frames, the screen passed 3.2× more decodes, and at equal decodes it found about 10% fewer additions than the old test (the old test's full count of edge samples penalises energy just outside the template).

### A/B line arbitration (Workstream B, README_UPDATES.md §6)

Two receivers at one site can miss different transmissions. The
[`Arbiter`](include/adsb/ingest/arbiter.hpp) forwards the first copy of each
56- or 112-bit payload within the configured window. It drops later copies
and counts same-line repeats separately. Replies to interrogations can
legitimately repeat within milliseconds. The arbiter can merge such replies,
so use the pre-arbitration recordings to study reception on each antenna.

- **Hot path:** expire entries older than the window, one open-addressing lookup (exact compare of the 14-byte payload and its length, backward-shift deletion), insert or count. Fixed memory, no allocation, no waiting for the slower line. Up to four lines. If the table fills before the window ends the oldest entry leaves early (`evicted early` in the report).
- **Event time:** decisions use the records' `rx_ns`, so replaying a recording repeats them. In `adsb-live` the state thread merges the two lines' queues by `rx_ns` (one frame of lookahead per line; a frame that still arrives out of order has its time raised, `merge` in the report) and records every copy of both lines, so `adsb-replay --arb-window-us W` on that recording makes exactly the live run's decisions.
- **Mode A/C** (2-byte replies, the same for every aircraft on one code) pass through unarbitrated.
- **Measurements (§6.3):** per line: frames received, first copies, wins (frames several lines received where this line was first), late copies, frames only this line received; the win margin (later copy minus first, per winning line); and the relative radio clock of lines 0 and 1, a linear fit of `radio_ts(1) − radio_ts(0)` against line 0's counter (both 48-bit values unwrapped). Only DF17/18 pairs feed it: replies to interrogations can repeat byte for byte inside the window, and a copy of one reply paired with a copy of another would be a sample milliseconds off. A pair whose difference is more than 100 µs (plus 200 ppm of drift) from the last accepted pair's is rejected, and 64 rejections in a row restart the fit (a receiver restarted its counter). At one site the true arrival difference is about 0, so the slope is the two receivers' crystal offset in ppm (groundwork for multilateration, §15.4).
- **Windows:** the library and `adsb-replay` default to 5 ms. `adsb-live` picks 60 ms for Beast lines (readsb sends its output in batches of up to 50 ms, so two readsb's copies of a frame can arrive tens of ms apart) and twice the block duration for IQ lines (a block's frames are handed over together; with 16,384-sample blocks a 5 ms window missed 54 of 924 copies in the check below).
- **Tools:** `adsb-live --b-host H --b-port P` (line B from a second readsb) or `--iq-b PATH` (a second IQ input, with `--iq`); `adsb-replay --arbitrate [--arb-window-us N]`; `adsb-synth --lines 2 [--outage L:FROM:TO] [--line-b-delay US]`; `adsb-beast-serve --line N` serves one line of a recording.

```bash
# Two receivers, line B unplugged from 20 to 40 s: arbitrated replay
./build/release/tools/adsb-synth -o /tmp/ab.adsbrec --aircraft 300 --duration 60 --lines 2 --outage 1:20:40
./build/release/tools/adsb-replay /tmp/ab.adsbrec --arbitrate

# Live from two readsb instances (one per RTL-SDR)
./build/release/tools/adsb-live --port 30005 --b-port 30006 --record /tmp/ab-live.adsbrec
```

[`scripts/check-ab.sh`](scripts/check-ab.sh) (CI job `ab`, 22 checks) and `test_arbiter.cpp` (17 tests), on the laptop:

| Check | Result |
|---|---|
| Against the generator's ground truth (200 aircraft, 2 lines, 1% corrupted) | every distinct received frame forwarded exactly once, always its earliest copy; only-A / only-B / both and each line's wins equal the truth exactly; line A (250 µs faster) wins > 80% by a median of ~250 µs |
| Brute-force model, 200,000 random frames on 3 lines, tables of 16 / 64 / 1,024 entries | the same decision for every frame and the same counters, including early evictions |
| Relative radio clock | +18.000 ppm, the generator's line B drift, with a 34 ns residual (its tick rounding: 83 ns / √6); across a 48-bit counter wrap in a unit test |
| Replay, 200 aircraft × 30 s | output 25% larger than either line alone; the engine sees no duplicate; inline and two-thread replay decide alike and give the same output hash |
| Outages (one line unplugged for 15 s, or each line for 10 s in turn) | everything else unchanged (the generator draws the same numbers); no aircraft expires; no silence longer than one line's own longest |
| Live, two Beast servers into `adsb-live`, line B stopped after 2.5 s | both lines connect; replaying the run's recording repeats its arbitration line for line; line A carries on alone, all 200 tracks stay, nothing dropped; +18.000 ppm from the Beast timestamps |
| Live, two IQ receivers with independent noise (NF 20 dB), our demodulator on each line | the arbiter matches exactly the frames both demodulators decoded (744; counted apart from it, by payload and sample time) and forwards their union (1,138, 16% more than the better line's 979); line B's +20 ppm sample clock recovered as +20.000 ppm |

Cost: about **25 ns per frame** (`bench_arbiter.cpp`, M2), the same for real traffic and with 1,000× compressed time (4,500 frames inside the window); the decode + state stage after it is ~120 ns.

Review and mutation testing. An independent review found three bugs, all fixed with tests:
- the index stored the low 32 bits of the entry counter, so after 2^32 frames (about an hour at 1 M frames/s) one entry equalled the empty marker and corrupted the table; it now stores ring positions;
- two IQ lines ending together could both leave stopping `adsb-live` to the other;
- the IQ window was computed before the SigMF sample rate was read.

It also prompted the reply-pair filter and outlier rejection in the clock fit, unwrapping the difference (an offset near 2^47), one table size for live and replay, refusing line B on line A's own source, and guards in the check script. Mutation testing: the reviewer's 12 planted bugs and 11 more against the fixes were all caught. Making the survivors of the first round fail exposed a precision bug: the fit lost ~0.3 ppm when the difference was near 2^47 ticks (a double resolves 1/32 tick there), so it now works relative to its first point.

Engine output with and without the arbiter: the engine's own per-track duplicate filter already removed cross-line copies, so the output is nearly the same. In the 300-aircraft example 1 of 42,813 messages differs: line A delivered a DF4 reply before the track was confirmed (rejected), line B's copy came after (accepted); with the arbiter B's copy is a duplicate, as with one receiver.

## Indicative numbers (Apple M2 laptop, not the benchmark host)

| Measurement | Result |
|---|---|
| CRC-24 syndrome | 8 ns |
| Decode one DF17 frame | 22 ns |
| CPR global decode | 19–30 ns |
| Track lookup, 4,000 aircraft | flat table **2.4 ns** vs `unordered_map` 8.1 ns |
| Track insert + erase churn | flat table **19–28 ns** vs `unordered_map` 190–210 ns |
| Full engine (decode + state) per frame, 300 aircraft | 118 ns flat vs 124 ns naive. At this size the table is not the bottleneck; decoding and CPR are. |
| Pipeline latency at 65k frames/s, frame in → state updated | optimized p50 0.38 µs / p99 1.8 µs / p99.9 21 µs; naive p50 1.2 µs / p99 29 µs / p99.9 830 µs |
| Feed, publish → applied in a subscriber on the same host (UDP loopback, 11k messages/s, no loss) | unicast p50 49 µs / p99 79 µs. Over macOS loopback **multicast** the p99 is about 26 ms: the macOS kernel occasionally holds multicast datagrams; unicast on the same machine does not. The p50 is mostly the subscriber's `poll()` wake-up. |

The Apple timer runs at 24 MHz, so latencies are quantized to about 42 ns.
For Linux results see the [December 20 Xeon benchmarks](../bench/results/2026-12-20-xeon.md).
The reruns processed about 2.84 million records/s in maximum-speed offline
replay with 10,000 aircraft. The [separate saturation tests](../bench/results/2026-12-20-xeon.md#saturation)
measured input drops and receive-to-state latency under six-second loads.
The host report also covers [UDP loss and delivery latency](../bench/results/2026-12-20-xeon.md#io_uring-loopback-comparison).

## How correctness is checked

| Area | Evidence |
|---|---|
| CRC-24 | Published frames have zero syndrome; the table matches bitwise division; every single-bit error is detected; Address/Parity recovery |
| Decoder | Published vectors from *The 1090 MHz Riddle* and pyModeS (also target state TC 29 and Comm-B 1,0 1,7 2,0 4,0 5,0 6,0, each checked for a clean CRC or a plausible recovered address); synthetic frames for every DF, TC 31 versions 0–2 airborne and surface, and each Comm-B format rule (status bits, reserved bits, ranges, an MB field both 5,0 and 6,0 accept is left undecoded); single-bit repair fixes every bit outside the format field, never a format bit (a DF19 read as DF17), never a two-bit error (all 5,671 pairs), never an Address/Parity frame; in the track engine a repaired frame only updates a track a clean frame confirmed (1 M random DF17 frames, some of which "repair", create no track), 20,000 repaired frames of a confirmed aircraft are all recovered, and a repaired copy of a frame seen clean on another line is a duplicate; random valid frames stay in physical ranges; `fuzz_decoder` covers repair and the new fields. An independent review (against pyModeS and readsb) found that repaired frames could create phantom aircraft (readsb refuses that too), that TC 31's heading-reference bit was inverted, that a 6,0 rule comparing baro and inertial vertical rates made 5% of real 6,0 replies with transient rates read as 5,0, that duplicates were hashed before repair, and that a repaired frame lost its syndrome; all fixed with tests. Mutation testing: 40 of 40 planted bugs caught |
| Encoders | Reproduce the published example frames exactly; round trips through the decoder over the full altitude, squawk, velocity, position, and surface-speed ranges |
| CPR | Riddle and pyModeS examples; NL table against the closed form; 100k random global/local round trips; zone-boundary rejection |
| Altitude | Exhaustive Gillham Gray-code property check over all 1,280 codes; the encoder (`feet_to_gillham`) inverts the decoder on every one of them, one code per 100 ft step |
| SPSC ring / pipeline | Edge cases; two-thread stress with torn-slot detection; pipeline replay under ThreadSanitizer; GenMC model with mutants and `adsb-ring-stress` on x86 and ARM (`spec/memory-model/`) |
| Histogram | Exhaustive bucket tiling; error bound; percentiles against exact sort; every integer percentile of 1..100 |
| Beast | Every chunking of a stream heavy with `0x1A`; garbage, unknown types, truncation, reset |
| Recording | Round trip (with flags); empty file; corruption detected by CRC; truncated file recovers every complete record; bad records rejected; version 1 files read with flags 0; unknown flag bits rejected. Python reader ([`scripts/test_adsbrec.py`](scripts/test_adsbrec.py), 15 tests, CI job `protocol`): files built from the layout comment, both versions, header fields, every rejection (magic, version, header size, length vs type, rx order, unknown flag bit with a matching CRC, count, CRC, missing footer), truncated recovery, a file from `adsb-synth` (with `ADSB_BUILD`); mutation 13 of 13 caught |
| Track store | 300k-operation randomized differential test against `std::unordered_map` (including clustered keys); probe lengths at full load |
| Track engine | Unit tests for each rule. **End to end against ground truth:** 60 aircraft, 2 lines, 1% corrupted frames. Zero phantom tracks, every reported position within 12 m of the true transmitted position, callsigns/squawks/categories correct, duplicates filtered, every track expires. **Feed v1 fields** (`adsb-synth --avionics`: 300 aircraft, ADS-B versions 0–2, 39 type-code/supplement rows from a NIC table written apart from the decoder's): every track's final `nic` and `adsb_version` equal the simulated ones, headings within 2.5° and airspeeds within 1.5 kt of the truth with the right TAS/IAS and true/magnetic flags; unit tests for the pair minimum, local fixes against the track, supplement expiry, rebroadcast and reserved-version statuses, NIC-C's class-code guard, and each `update_mask` bit. An independent review against readsb's source found that `bench/legacy/analyze.py` still parsed 64-byte updates (the benchmark's "after" numbers would have come out empty), and five differences from readsb (local fixes did not keep the track's lower NIC, supplements never expired, bit 8 read as NIC-B for TIS-B/ADS-R where it is IMF, reserved versions read as version 2, NIC-C read without its class-code guard); all fixed with tests. Mutation testing: 28 of 28 planted bugs caught (a 29th was equivalent; the dead check it exposed was removed). **Bad positions** (found by the pyModeS cross-check, `bench/crosscheck`): one CRC-valid frame with corrupt CPR fields used to stay in its slot, keep pairing, and after three rejections re-anchor the track on a phantom (A12AA1 near Chicago shown in Antarctica for 5 s); tests replay real frames of two such aircraft and a placeholder surface frame (CPR 0/0), plus corrupt frames in a track's first pair and right after a reset, sparse surface frames near and far from the receiver, and ground state on rejection. On the professor's first day (24 h) positions > 500 km from the receiver went from 83 on 21 aircraft to 4, all from one real FL450 aircraft 505 km out (re-anchorings 86 → 1, rejections 362 → 190); on the evening hour the pyModeS cross-check still agrees on every field and every position to 7 mm, and surface frames only pyModeS placed fell from 37 to 0. Mutation testing of this rule: 17 of 18 caught (survivor equivalent) |
| Determinism | Same output hash across repeated runs, paced and max speed, inline and pipeline, optimized and naive builds (`scripts/check-determinism.sh`, CI) |
| Feed protocol | Golden packet decoded and re-encoded identically in C++, Python, and JavaScript; every truncation rejected; generated code checked for staleness in CI |
| Gap recovery | TLA+ model checked by TLC ([`spec/`](../spec/)); deliberately broken variant fails |
| Feed subscriber | A unit test for each rule (gap, overlap, duplicate, heartbeat tail, timeout retry, chunked requests, NAK, stale NAK, older/newer snapshot, late join, restart, stale session, end of session, window overflow, unknown types). A **randomized simulation** of 85 runs (loss, duplication, reordering, long delays, outages, lost requests and replies, slow and failed snapshots, a 256-message ring, restarts, late joins) checks the TLA+ invariants at every step: messages applied in order exactly once, and the book always equal to the publisher's as of `expected − 1`. It also checks that every recovery path actually ran. |
| Deterministic simulation | `adsb-dst` (above): 200,000 quick and 5,000 deep worlds pass (laptop, about 1,500 and 70 seeds/s on 8 threads); in CI 40,000 new seeds per push under GCC and Clang (equal sweep hashes) and a nightly 40-minute sweep (`.github/workflows/dst-nightly.yml`). `test_dst.cpp`: a sweep with non-vacuity counts (NAKs, snapshots, session changes, stale packets, window overflows, truncated replies, queue overflows, stalls), same seed same run, and two sabotaged worlds (a corrupted retransmit, a snapshot one message ahead) that the checks must catch. It found four subscriber defects, all fixed in C++ and in the gateway's JS port, with unit tests in both: (1) a late packet of the old session around a restart could leave a subscriber live on the dead session forever (a change of session is now confirmed by the snapshot server, in the background: the subscriber stays live, so a busy server, which takes 16 snapshot clients, delays nothing); (2) an asynchronous snapshot fetch asked for before a session change, answered by a server that died since, could do the same (an answer is used only if no change of session happened since the request: the subscriber counts session changes, because after two quick restarts the stale answer can carry the very session the subscriber has moved to — found by a CI sweep, seed 40013996); (3) a reply truncated by the server's cap waited a full retransmit timeout before the rest was asked for (a short final reply packet now completes the request); (4) requests larger than the window were thrown away when reply packets reordered (now clamped to the window). Not reachable at simulated rates: a full publisher log during a recovery stall (modeled: the publisher blocks), since deep worlds publish at most 100 messages/ms. Mutation testing: see the PR. |
| Feed over sockets | Publisher → UDP → subscriber with the recovery servers on their own thread: no loss, batched with feed and reply loss, a 64-message ring (snapshot fallback), a late joiner, and multicast to two subscribers. The final books are byte-identical. `scripts/check-feed.sh` repeats this with the real tools and also checks that the publisher's book equals a plain deterministic replay's. |
| AF_XDP reception | `test_xdp_receiver.cpp`: a small eBPF interpreter runs the exact program on crafted frames, faulting on any read outside the packet or of an unset register: the feed is redirected to the frame's queue, with addresses and ports whose bytes are above 0x7F; ARP, IPv6, IP options, fragments (DF alone is not one), TCP, other ports and addresses pass; no frame shorter than the headers is read past its end; and for every header byte the program and `udp_payload` agree. Live over the veth pair (CI job `xdp`, as an unprivileged user with file capabilities): unicast and multicast arrive intact and in order through the XSK and none through the kernel socket; other ports still reach the kernel; closing detaches the program; a second receiver on the device is refused with a clear message; `SubscriberClient` rebuilds the publisher's book from AF_XDP alone; `check-feed.sh` with `FEED_RX=xdp` covers live recovery with injected drops on the AF_XDP path, snapshot recovery, and a publisher restart. Mutation testing: 18/18 planted bugs caught (program bounds, version/IHL, fragment mask, 64-bit address compare, port offset, fallback action, map key, UDP check; parser lengths and padding; fill ring and RX consumer; map size; client integration, kernel counter, port 0, fault injection). An independent review found no correctness bug; its points (header checksum, MTU check, snapshot recovery untested over AF_XDP, a leaked fd on the verifier-log retry, CLI checks) are fixed |
| Synthetic IQ | [`test_iq.cpp`](tests/test_iq.cpp) (53 tests): portable math against libm; link budget (free-space loss, dipole pattern, horizon and diffraction); two-ray bounce against a brute-force search for the reflection point on the sphere (path difference within 1% at 10–200 km, divergence factor), none beyond the horizon; echo delay, its own Doppler, its legs' diffraction; Doppler sign and size; LO error; input validation; the waveform carries the right bits at 2.0, 2.4, 8 and 12 MS/s in every format after quantization; pulse positions and amplitude; the carrier frequency in the samples equals the truth (within 0.01 Hz at 12 MS/s); noise power and independent noise per chunk; DC offset and IQ imbalance sample by sample; collisions flagged (also spans that just touch) and the scene equal to the sum of its messages; a message straddling a chunk boundary equal to the same message inside a chunk; the recording extended for late messages; a pinned cross-platform hash. Mutation testing: 28 of 29 planted bugs caught without the hash test (the survivor, a redundant horizon guard, is equivalent). An independent review found 3 bugs (unvalidated inputs could give NaN samples and invalid JSON; a tail of 1e14 overflowed the sample count) and 6 weaknesses (annotations past the end of the data; a flat-ground bounce on a curved-Earth model; the delayed-path phase from the transmit frequency instead of the LO; echoes ignoring the horizon; the Beast parser misreading frames after a status frame; vacuous tests): all fixed, with tests. End to end: readsb decodes the files (above) |
| Demodulator | [`test_demod.cpp`](tests/test_demod.cpp) (54 tests, by default flips only DF11/17/18 (both recovered, no Address/Parity frame added) and Address/Parity flips require opt-in; with opt-in, weak-bit flips: 300 low-SNR replies of a known aircraft gain 18 (one flip, pool 2) and 37 (two flips, pool 2) frames, none wrong, every plainly read frame still found at its start, flipped bits never in the format field or DF11's code bits; nothing for unknown aircraft, and a flipped reply does not keep an address known; `sc16q11` full scale; `--fix` only for known aircraft), mostly on its own ideal PPM renderer (independent of the generator): every rate from 2.4 to 100 MS/s and every fractional start decodes exactly with the start within 20 ns; the 2.0 MS/s blind phase (the half-bit comparison fails, the sequence detector reads it); all four formats agree; DF11 interrogator codes 1–79 accepted, 80 and up rejected; Address/Parity frames only from addresses a DF11/17/18 showed, and not after the TTL; the single-bit fix only when asked, never on the format bits (a DF19 with bit 3 wrong reads as a DF17), with the corrected address; noise, silence, a carrier, clipping, a square wave and NaN/inf give no frames, and noise passes the gate at about 1%; decode rate against amplitude, with and without the sequence detector; output independent of the feed() split and of the block size, also under noise that changes within a block; flush at the end; a reply starting under the previous one's tail; back-to-back frames; Beast round trip; generator scenarios against their truth (≥ 97% clean at 15–30 dB, no false DF17, starts within half a sample); a pinned hash, equal on macOS Clang, Linux GCC 14 and Clang 18. `fuzz_demod`: arbitrary samples in every format up to 100 MS/s; every frame passes its CRC or carries an address seen before; the same frames with a 1,024- or 65,536-sample block size. An independent review found 3 bugs: the noise-estimate ring held 16 blocks while one feed completes 64 (the floor came from later samples, so the output depended on the block size); the timing search wrote before its buffer at 60–100 MS/s; `--fix` reported, and whitelisted, the uncorrected address. All are fixed and tested, along with NaN input, the output array's size and the CLI's error handling. Mutation testing: 25 of 31 planted bugs caught without the hash test. Of the 6 survivors, 4 change nothing observable: the end-of-stream fit check (the zero padding already fails such frames), the phase tie-break, the preference for a clean DF11 reading, and the output array's size (frames cannot come closer than 64 µs unless they overlap). The other 2 are the quiet-part check, which only saves time, and the timing search's margin, which no test drives to its reach; an explicit bounds check now backs that margin. End to end: `scripts/check-demod.sh` (above) |
| Mode A/C | `test_mode_ac.cpp` (21 tests): the code-word layout against readsb's bit assembly (written out independently) for every code; a rendered reply (own renderer) decoded at 2.0, 2.4, 6 and 8 MS/s, 18–30 dB, four fractional starts, seven codes (start within 0.5 samples; every one at 30 dB); SPI; a pulse in X or an empty slot rejects; overlapping replies at six offsets and four level ratios never give a code or start neither has, and similar-strength ones are dropped; a reply under a decoded Mode S frame is skipped, and one just before a Mode S frame is found and comes out first wherever a `feed()` ends; few detections in noise; Beast type '1' at F2; generator replies carry the squawk or altitude, at the configured rate, none from the ground, SPI only in Mode A; Mode S messages, samples and the default metadata unchanged by Mode A/C; Mode S frames byte-identical with Mode A/C on; output independent of the input split; a pinned hash; the track engine, arbiter and IQ source handle 2-byte frames. `fuzz_demod` runs every input with Mode A/C on too. Mutation testing: 22 of 22 planted bugs caught (Gillham encoder, slot layout, each rejection rule, gap leakage, per-slot gain, Mode S overlap, residual, timing climb, the time-order merge and hold-back, the scan lag, the Beast timestamp, generator rounding, SPI, ground aircraft, the IQ source's record type, the engine's count); the hold-back mutant first survived and a test was added for it |
| IQ ingest | [`test_iq_source.cpp`](tests/test_iq_source.cpp) (16 tests): the block ring fills, refuses, and frees in order, and across two threads delivers whole blocks in order with every miss counted as a drop; `Demodulator::skip` keeps frames after a gap on the original sample clock and creates no frame, `skip(0)` changes nothing; `IqSource` unpaced gives exactly the demodulator's frames for 4K/16K/64K blocks, also from a pipe written in odd-sized pieces, timed on the sample clock; paced, frame times follow the paced clock, no frame reaches the sink before its last sample is due, and few times need raising; a slow consumer loses whole blocks, counted, and what is decoded is still real; stop ends a run (also during a long pacing sleep); an invalid configuration allocates nothing. The timing tests pace at a fraction of what the build's demodulator manages, so they also hold in debug and sanitizer builds. An independent review found 5 defects: timing tests that failed under sanitizers; unpaced input timed by read speed (98% of frame times raised, 1,759 real frames then dropped as duplicates); a pacing sleep that ignored stop; sizes allocated before validation; frames lost on `skip(0)`. All are fixed with tests, and TSan and ASan found no races or memory errors. Mutation testing: 16 of 19 planted bugs caught; the survivors are a defensive clamp, a redundant end-of-input break, and stale noise slots, which give the same minimum. Each record says whether the demodulator repaired a bit (`--fix`) or flipped weak bits (checked against the demodulator alone). End to end: `scripts/check-iq-live.sh` (above) |
| A/B arbitration | `test_arbiter.cpp` (17 tests) and `scripts/check-ab.sh` (22 checks), see *A/B line arbitration* above: ground truth from the generator, a brute-force model, outages, live Beast and IQ lines |
| Fuzzing | `fuzz_beast`, `fuzz_decoder`, `fuzz_packet`, `fuzz_feed` (snapshot stream, subscriber datagrams, retransmit requests), `fuzz_demod` (sample streams), `fuzz_carrier` (samples, frames, positions) with invariant checks (round trips, no out-of-bounds reads, tracker never moves backwards, replies carry exactly the logged messages) |
| Test quality | Mutation testing: planted bugs in each module are caught by the suite |

## Limits and next steps

- **Decoder gaps:** TC 29 subtype 0 (DO-260A), DF19 and Comm-B registers other than 1,0 1,7 2,0 3,0 4,0 5,0 6,0 are not decoded; of the Comm-B values, the track engine uses only BDS 6,0 heading and indicated airspeed, for aircraft without ADS-B air data, and only when two replies agree (an inferred register can be wrong). Single-bit repair (`--fix` on `adsb-replay` and `adsb-live`, off by default) closes most of the gap to readsb: on the 1,000-aircraft comparison (`bench/legacy/compare-positions.sh`) the new decoder goes from 0.9964 to 0.9994 of readsb's positions; what remains is mostly readsb repeating unchanged positions, and frames with a wrong format bit, which are never repaired. GNSS height (TC 20-22) uses the 25 ft encoding, as readsb; real traffic rules out pyModeS's metres (`bench/legacy/README.md`, GNSS height).
- **Track engine:** `nic` follows readsb's rules (feed spec §3), so it inherits readsb's readings of versions 0 and 1 (e.g. bit 8 counts as NIC-B for TC 16 in every version); NACp and SIL (from TC 31 and TC 29) and NUCp (version 0 type codes) are carried in bytes 68–70. Heading and airspeed come from ADS-B velocity subtypes 3/4. For an aircraft without those for 30 s, they come from Comm-B BDS 6,0 instead: magnetic heading and IAS, `flags.kAirDataCommB`, confirmed by two agreeing replies. 5,0 (true track, TAS) is not used. The NIC supplements expire 60 s after the last TC 31 that set them, as in readsb; the version is kept for the track's lifetime, also as in readsb.
- **Overload:** defined and tested for `adsb-live` (above), and the conflated feed (§10.2) is built. The SDR → IQ ring boundary is defined and tested for IQ files paced like a receiver and for the RTL-SDR device path with a test device (`adsb-live --iq`); not yet on a real dongle, and there is no overload test of the replay/publish tools. `adsb-live`'s state thread spins when idle (one core), by design.
- **Feed transports:** kernel UDP, io_uring (publisher side only; subscribers receive with `recv()` or AF_XDP), and the shared-memory ring. AF_XDP is measured in copy mode only (zero-copy needs a supporting NIC); its reception binds one device queue (a multi-queue NIC needs flow steering to that queue, or feed frames on other queues go through the kernel socket) and takes the device's feed frames, so one AF_XDP subscriber per device; hardware timestamps (§9.4) are not built. io_uring sends are not zero-copy (`SEND_ZC` costs more than a copy below about 1.5 KB). The shm ring is not yet backed by explicit huge pages (Linux gets transparent huge pages when the kernel allows them for shmem). Its slot protocol (both the fence form and the TSan form) is model-checked with GenMC (`spec/memory-model/`); after a lap, readers resume with `resume_after_lap()`, since `next_seq()` can lag the lap just seen. IPv4 only. The subscriber's snapshot fetch blocks its thread (datagrams queue in the kernel meanwhile). The snapshot server copies the whole book on the recovery thread, which delays retransmits by that long (about 20 µs per 1,000 tracks). The retransmit server answers any requester (LAN only: no rate limit against spoofed requests). If the recovery thread stalls for long enough to fill its 65,536-entry log, the publisher waits rather than lose retransmit state. A reused session id cannot be detected by subscribers, so the tools generate a unique one per start.
- **Demodulator:** tested on synthetic IQ, the [November 30 single-channel recording](../REPRODUCING.md#november-30-real-iq-results) and [paired IQ](../REPRODUCING.md#december-8-paired-capture). It uses 4-lane SIMD through GCC/Clang vector extensions. It runs in `adsb-live` on IQ files and stdin. The live `--iq rtlsdr` path has passed tests with a test device and still needs a physical dongle run.
- **A/B processing.** The [December 9 study](../bench/coherent/DEC09_BATCH.md) compares the independent channels. The [December 14 helicopter replay](../bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows) adds 62 broadcasts over the two-channel C++ union of 745. The stricter check excludes one of the 62 that MATLAB also read on a single channel. Absolute bearing still needs independent verification of the antenna positions and hardware phase.
- **Demo measurements.** The [RF statistics](../bench/group05/README.md#full-pass-rf-statistics) preserve receiver and channel evidence before frame arbitration. The [skyline study](../bench/coherent/SKYLINE.md) describes the camera fit, clock uncertainty and modeled signal path.
- The WebSocket gateway (Node) is in [`gateway/`](../gateway/README.md).

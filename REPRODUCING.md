# Reproducing the Results

This guide covers Group 09's signal recovery, decoder cross-checks, sample timing and replay. It also preserves procedures for measuring the feed infrastructure and comparing it with the Fall 2025 system. CI runs the scripted correctness checks. Offline studies identify their own inputs, reference and matching criteria.

For analytics experiments, report exact payload/time matches, missing or extra outputs, distinct aircraft and the reference used. An error relative to synthetic truth, a relative clock residual between receivers, and a camera synchronization error are separate measurements. For throughput and latency experiments, laptop medians are indicative and loaded hosts can inflate tail percentiles. Use the [benchmark-host suite](#benchmark-host-suite) when characterizing host timing.

Paths are relative to the repository root unless a command first changes directory. Keep captures and generated output outside Git. Follow the university's data-access arrangements for private recordings.

## Contents

1. [Prerequisites](#prerequisites)
2. [Build and test suites](#build-and-test-suites)
3. [Determinism](#determinism)
4. [Protocol generation](#protocol-generation)
5. [Formal models: TLA+ and GenMC](#formal-models-tla-and-genmc)
6. [Feed and transports](#feed-and-transports)
7. [Overload](#overload)
8. [Deterministic simulation](#deterministic-simulation)
9. [Gateway and the browser map](#gateway-and-the-browser-map)
10. [Before/after benchmark against the Fall 2025 system](#beforeafter-benchmark-against-the-fall-2025-system)
11. [Live ingest against readsb](#live-ingest-against-readsb)
12. [Synthetic IQ, demodulator, IQ live, A/B arbitration, carrier frequency](#synthetic-iq-demodulator-iq-live-ab-arbitration-carrier-frequency)
    - [December 8 paired capture](#december-8-paired-capture)
    - [Offline A/B IQ diversity](#offline-ab-iq-diversity)
    - [December 9 skyline pilot](#december-9-skyline-pilot)
    - [RF evidence for the skyline demo](#rf-evidence-for-the-skyline-demo)
    - [Experimental Kalman position and repair studies](#experimental-kalman-position-and-repair-studies)
    - [Interference cancellation on real IQ](#interference-cancellation-on-real-iq)
    - [Three-receiver comparison (Dec 14)](#three-receiver-comparison-dec-14)
13. [Microbenchmarks](#microbenchmarks)
14. [Benchmark-host suite](#benchmark-host-suite)
15. [What needs hardware](#what-needs-hardware)

---

## Prerequisites

From [SETUP.md](SETUP.md) §2:

| Need | For |
|---|---|
| CMake 3.25+ for presets or 3.24+ for direct builds, a C++20 compiler (GCC or Clang, Apple Clang 15+ on macOS) and Git. Ninja is optional. | Everything in `core/` |
| Internet access on the first test or benchmark build | CMake downloads GoogleTest or Google Benchmark as needed |
| Python 3 | `protocol/gen.py`, the scoring scripts, the benchmark analysis |
| Node 22 | `gateway/`, the JavaScript protocol test |
| Java 11+ and curl | TLC (`spec/run-tlc.sh`) |
| Docker, about 2 GB free disk | Before/after benchmark, live ingest, Linux checks from a Mac, GenMC on a Mac |
| Linux with `liburing-dev`, `pkg-config` | io_uring transport |
| Linux, root or file capabilities, a veth pair or two NIC ports | AF_XDP |
| readsb v3.16.21 built with `RTLSDR=no` | Scoring the IQ generator and comparing the demodulator (optional for `check-demod.sh`) |

On Ubuntu 24.04: `sudo apt-get update && sudo apt-get install -y build-essential cmake ninja-build git clang liburing-dev pkg-config`.

---

## Build and test suites

### Presets

From `core/` (SETUP.md §3–4, core/README.md *Build and test*):

```bash
cd core
cmake --preset debug && cmake --build --preset debug -j && ctest --preset debug
cmake --preset asan && cmake --build --preset asan -j && ctest --preset asan
cmake --preset tsan && cmake --build --preset tsan -j && ctest --preset tsan
cmake --preset release && cmake --build --preset release -j && ctest --preset release
cmake --preset naive-baseline && cmake --build --preset naive-baseline -j && ctest --preset naive-baseline
```

| Preset | What it is |
|---|---|
| `debug` | Debug build, tests, tools |
| `asan` | AddressSanitizer + UndefinedBehaviorSanitizer |
| `tsan` | ThreadSanitizer (required for anything with threads or atomics) |
| `release` | Optimized build, tests, tools. Most commands below use `core/build/release/tools/` |
| `naive-baseline` | Mutex queues and `std::unordered_map` instead of the SPSC ring and the flat table; the same tests must pass |
| `bench` | `-O3`, native CPU, LTO, Google Benchmark |
| `fuzz` / `fuzz-standalone` | libFuzzer (Linux, LLVM clang) / portable driver (macOS) |

Expected: `100% tests passed`. Each preset builds into `core/build/<preset>/`. Add `-DADSB_WERROR=ON` to the configure step to build like CI. On Linux, sanitizer runs may need `sudo sysctl -w vm.mmap_rnd_bits=28` (SETUP.md §12).

**CI:** job `test` runs `cmake --preset P -G Ninja -DADSB_WERROR=ON`, build, `ctest --preset P` for GCC 14 and Clang 18 × `debug`, `asan`, `tsan`, `release`, plus GCC `naive-baseline`.

Note: `core/build/` is shared by every branch. After switching branches, rebuild all tools before running the integration scripts, or they mix binaries from two versions.

### Linux GCC/Clang check from a Mac

macOS presets do not use `-Werror`, and GCC flags warnings Clang does not. From the repository root, with Docker running (SETUP.md §10 uses `g++`; this is the same with GCC 14, as in CI):

```bash
docker run --rm -v "$PWD":/src:ro ubuntu:24.04 bash -c "apt-get update -qq && apt-get install -y -qq cmake ninja-build g++-14 ca-certificates >/dev/null && CXX=g++-14 cmake -S /src/core -B /tmp/b -G Ninja -DCMAKE_BUILD_TYPE=Release -DADSB_WERROR=ON && cmake --build /tmp/b && ctest --test-dir /tmp/b"
```

Mount the whole repository, not only `core/`: tests read `protocol/golden/`. For Clang, install `clang-18` and set `CXX=clang++-18`. CI's `benchmarks build` and `gcc / naive-baseline` jobs also compile `core/bench/`, so add `-DADSB_BUILD_BENCH=ON` to catch warnings there. A container is fine for correctness, not for latency.

### Fuzzing

From `core/` (SETUP.md §7):

```bash
cmake --preset fuzz-standalone && cmake --build --preset fuzz-standalone -j        # macOS, any compiler
./build/fuzz-standalone/fuzz/fuzz_decoder -runs=1000000 -max_len=15 fuzz/corpus/decoder
./build/fuzz-standalone/fuzz/fuzz_beast -runs=300000 fuzz/corpus/beast

cmake --preset fuzz && cmake --build --preset fuzz -j                              # Linux, LLVM clang
./build/fuzz/fuzz/fuzz_decoder -max_total_time=300 fuzz/corpus/decoder
```

Targets: `beast`, `decoder`, `packet`, `feed`, `demod`, `carrier`, each with a corpus in `core/fuzz/corpus/`. **CI:** job `fuzz` runs each target for 60 s with clang 18 (`fuzz_$target -max_total_time=60`); crashes are uploaded as `crash-*`.

---

## Determinism

The replay contract (README_UPDATES.md §11.2): one recording and one build give byte-identical output at any speed, inline or two-thread, in the optimized and the naive build, and with GCC and Clang (possible because every target builds with `-ffp-contract=off`).

```bash
cd core
cmake --preset release && cmake --build --preset release -j
cmake --preset naive-baseline && cmake --build --preset naive-baseline -j
./scripts/check-determinism.sh build/release build/naive-baseline
```

Exits nonzero on any mismatch. **CI:** job `determinism` also compares a Clang 18 build: `./scripts/check-determinism.sh build/release build/naive-baseline build/clang-release`.

By hand (SETUP.md §5):

```bash
./build/release/tools/adsb-synth -o /tmp/traffic.adsbrec --aircraft 200 --duration 120 --lines 2
./build/release/tools/adsb-replay /tmp/traffic.adsbrec                          # counters + SHA-256 of the engine output
./build/release/tools/adsb-replay /tmp/traffic.adsbrec --pipeline --speed 20    # two threads, latency percentiles: same hash
./build/naive-baseline/tools/adsb-replay /tmp/traffic.adsbrec --pipeline --speed 20
```

| Result | Source | Where measured |
|---|---|---|
| Pipeline latency at 65k frames/s, frame in → state updated: optimized p50 0.38 µs / p99 1.8 µs / p99.9 21 µs; naive p50 1.2 µs / p99 29 µs / p99.9 830 µs | core/README.md *Indicative numbers* | Laptop. **Benchmark host** (pinned: `adsb-replay ... --cpus 2,3`) |

---

## Protocol generation

The feed's wire format is defined once in `protocol/schema/feed_v1.json`; `protocol/gen.py` generates the C++, JavaScript and Python code. From the repository root (SETUP.md §6):

```bash
python3 protocol/gen.py --check                                     # generated files are up to date
python3 -m unittest discover -s protocol/tests                       # Python golden-packet tests
node protocol/tests/test_feed.mjs                                    # JavaScript golden-packet tests
```

After editing the schema, run `python3 protocol/gen.py` (never edit the generated files). **CI:** job `protocol`, the same three commands.

---

## Formal models: TLA+ and GenMC

### TLA+ model of gap recovery

```bash
bash spec/run-tlc.sh
```

Needs Java 11+ and curl. Downloads `tla2tools.jar` v1.7.4 into `spec/.tools/` (SHA-256 checked), runs three configs and compares each with its expected outcome; logs in `spec/out/*.out`.

| Config | Expected | Measured (spec/README.md, macOS, 8 workers) |
|---|---|---|
| `MC.cfg` | exit 0: every invariant and liveness property holds | 1,457,453 states, 211,522 distinct, 23 s |
| `MC_NoSnapshot.cfg` | exit 13: liveness violated (no snapshot fallback) | 3 s |
| `MC_Reach.cfg` | exit 12: `NeverSnapshot` violated (the snapshot path is reachable) | < 1 s |

About 30 s in total. **CI:** job `tlc` (Java 21, CI limit 15 min).

### GenMC model checking of the lock-free rings

GenMC needs LLVM 19 on Linux. From a Mac, in Docker (spec/memory-model/README.md):

```bash
docker run --rm -v "$PWD":/src:ro ubuntu:24.04 bash -c \
  "cp -r /src/spec /tmp/spec && G=\$(bash /tmp/spec/memory-model/build-genmc.sh) && GENMC=\$G bash /tmp/spec/memory-model/run.sh"
```

On Ubuntu 24.04 directly: `GENMC=$(bash spec/memory-model/build-genmc.sh) bash spec/memory-model/run.sh`. Building GenMC takes about 10 minutes (and a few GB of memory: do not run it next to a large build); `run.sh` takes 15–30 s. Expected: the 6 correct models verify and all 20 mutants are caught (the run fails otherwise). **CI:** job `memory-model` (GenMC v0.20.0 build cached, CI limit 30 min).

### Ring stress on real hardware

```bash
cd core
cmake --preset release && cmake --build --preset release -j
./build/release/tools/adsb-ring-stress --seconds 3600 --seed 7
```

Run it on ARM if possible. **CI:** job `ring-stress`, 60 s on `ubuntu-24.04` and `ubuntu-24.04-arm` (`adsb-ring-stress --seconds 60 --seed <run number>`).

---

## Feed and transports

All from `core/` after a release build. Each script takes a build directory and prints `PASS`/`FAIL` per check; it exits nonzero if any check fails. `KEEP=1` keeps a script's work directory.

### Kernel UDP feed: loss, snapshots, late join, restart

```bash
FEED_IFACE=127.0.0.1 scripts/check-feed.sh build/release
```

15 checks: three subscribers (no extra loss; bursts of 4,000 lost datagrams that outrun a 2,048-message ring and force snapshots; a 1.5 s late joiner) and a publisher restart. Every subscriber's book must equal the publisher's, and the publisher's must equal a plain replay's. **CI:** job `feed` (CI limit 15 min).

By hand (core/README.md *Using the tools*): start a subscriber, then the publisher; both print the same `book digest` line.

```bash
./build/release/tools/adsb-feed-cli --feed 239.19.0.1:41900 --interface 127.0.0.1 --until-end &
./build/release/tools/adsb-publish /tmp/traffic.adsbrec --feed 239.19.0.1:41900 --interface 127.0.0.1 --speed 10 --drop-rate 0.01
```

| Result | Source | Where measured |
|---|---|---|
| Publish → applied in a subscriber, UDP loopback unicast, 11k msg/s, no loss: p50 49 µs, p99 79 µs (macOS loopback multicast has ~26 ms p99 stalls) | core/README.md *Indicative numbers* | Laptop. **Benchmark host** |

### Shared-memory ring

```bash
scripts/check-shm.sh build/release
./build/release/tools/adsb-shm-bench --rate 100000 --cpus 2,3        # ring alone
./build/bench/bench/adsb_bench --benchmark_filter=Shm                 # needs the bench preset (see Microbenchmarks)
```

`check-shm.sh`: 13 checks (a subscriber that keeps up, one lapped and resynced by snapshot, a late joiner, a publisher restart). End to end: publish with `--shm NAME` on `adsb-publish` or `adsb-live`, subscribe with `adsb-shm-cli --name NAME`. **CI:** job `shm`.

| Result | Source | Where measured |
|---|---|---|
| Ring alone, write → read on another thread, 100k msg/s: p50 125 ns, p99 209 ns (target p99 < 500 ns) | core/README.md | Laptop (24 MHz timer, no isolation). **Benchmark host** |
| End to end `adsb-publish --shm` → `adsb-shm-cli`, 300 aircraft at 10×: p50 125 ns, p99 3.2–3.7 µs | core/README.md | Laptop. **Benchmark host** |

### Conflated feed

```bash
FEED_IFACE=127.0.0.1 scripts/check-conflate.sh build/release
```

23 checks, from `adsb-publish` and `adsb-live` (fed by `adsb-beast-serve`): subscribers that keep up, lose bursts, or join late end with the main feed's state (by state digest); deletes cross the conflated feed; the conflated feed is the same at 10× and full speed and sends fewer updates. **CI:** job `conflate`. Enable on the tools with `--conflate GROUP:PORT` (and `--conflate-hz`).

### io_uring (Linux)

```bash
cmake -S . -B build/uring -G Ninja -DCMAKE_BUILD_TYPE=Release -DADSB_WERROR=ON -DADSB_IO_URING=ON
cmake --build build/uring
ctest --test-dir build/uring -R "Uring|^FeedTx\." --output-on-failure
FEED_IFACE=127.0.0.1 FEED_TRANSPORT=uring scripts/check-feed.sh build/uring
FEED_IFACE=127.0.0.1 FEED_TRANSPORT=uring-nosqpoll scripts/check-feed.sh build/uring
FEED_TRANSPORT=uring scripts/check-overload.sh build/uring
build/uring/tools/adsb-tx-bench --seconds 2 --rounds 2
```

`-DADSB_IO_URING=ON` fails the build if liburing is missing (instead of compiling a stub and skipping the tests). In Docker, io_uring needs `--security-opt seccomp=unconfined`. **CI:** job `uring` (the same steps; it also checks no io_uring test was skipped).

| Result (1,200-byte datagrams, 100k/s, loopback) | Source | Where measured |
|---|---|---|
| `send()` p50: kernel 1,459 ns, io_uring SQPOLL 208 ns, no SQPOLL 1,625 ns; send → recv p50 1.5 / 1.7 / 1.6 µs | core/README.md | Linux 6.10 in Docker on the laptop, load 10–13, medians only. **Benchmark host** (`bench/lab/run.sh`, step `transports`) |

### AF_XDP (Linux, both sides)

Over a veth pair (core/README.md; needs `CAP_NET_ADMIN`, `CAP_NET_RAW`, and `CAP_BPF` for the receiving side; in Docker add `--cap-add NET_ADMIN --sysctl net.ipv4.conf.all.accept_local=1 --sysctl net.ipv4.conf.all.rp_filter=0`):

```bash
cmake -S . -B build/xdp -G Ninja -DCMAKE_BUILD_TYPE=Release -DADSB_WERROR=ON -DADSB_AF_XDP=ON && cmake --build build/xdp
ip link add veth0 type veth peer name veth1
ip addr add 10.11.0.1/24 dev veth0 && ip addr add 10.11.0.2/24 dev veth1
ip link set veth0 up && ip link set veth1 up
ip neigh replace 10.11.0.2 lladdr "$(cat /sys/class/net/veth1/address)" dev veth0 nud permanent
ADSB_XDP_TEST=10.11.0.1,10.11.0.2 ctest --test-dir build/xdp -R Xdp
FEED_TRANSPORT=xdp FEED_IFACE=10.11.0.1 FEED_SUB_IFACE=10.11.0.2 scripts/check-feed.sh build/xdp
FEED_TRANSPORT=xdp FEED_RX=xdp FEED_IFACE=10.11.0.1 FEED_SUB_IFACE=10.11.0.2 scripts/check-feed.sh build/xdp
FEED_TRANSPORT=xdp OVL_FEED_HOST=10.11.0.2 OVL_PUB_IFACE=10.11.0.1 scripts/check-overload.sh build/xdp
```

The live AF_XDP tests are skipped unless `ADSB_XDP_TEST` is set, so a plain `ctest` does not exercise them. AF_XDP UMEMs count against `RLIMIT_MEMLOCK` (8 MiB on GitHub runners).

For latency, CI puts the receiver in its own network namespace so kernel UDP also crosses the veth (job `xdp`, last step, as root):

```bash
ip link add vb0 type veth peer name vb1 && ip netns add rx && ip link set vb1 netns rx
ip addr add 10.12.0.1/24 dev vb0 && ip -n rx addr add 10.12.0.2/24 dev vb1
ip link set vb0 up && ip -n rx link set vb1 up
build/xdp/tools/adsb-tx-bench --transport kernel,xdp --rx all --interface 10.12.0.1 --dest 10.12.0.2 \
  --rx-netns rx --xdp-mode copy --seconds 2 --rounds 2
```

**CI:** job `xdp` (veth pair, file capabilities instead of sudo, the feed suite both ways, the overload suite, the bench for the log).

| Result (veth, receiver in a netns, 100k/s × 1,200 B, medians) | Source | Where measured |
|---|---|---|
| Send, copy mode: `send()` p50 kernel 750 ns, AF_XDP 750 ns; send → recv 1.0 µs both | core/README.md | Docker on the laptop, CPUs pinned. **Benchmark host** |
| Receive: kernel `recv()` 1.71 µs vs AF_XDP 1.13 µs send → recv p50 | core/README.md | Same. **Benchmark host** |
| Zero-copy | not measured | Needs a NIC with zero-copy driver support: **Benchmark host** (`bench/lab/run.sh --steps xdp`) |

---

## Overload

```bash
cd core
scripts/check-overload.sh build/release
```

25 checks. The state stage is slowed to a known cost (`--simulate-work-ns 10000`, about 90k frames/s), then `adsb-beast-serve` drives `adsb-live` at 0.5×, 2× and 10× that rate and through a 10× burst: loss only at the input boundary and counted, bounded queueing delay (`--max-queue 2048`), the load source stays on schedule, constant memory, the feed's subscriber still matches the publisher; `--overload block` is run for contrast. Transport variants: `FEED_TRANSPORT=uring|xdp` (see above). **CI:** job `overload` (and inside `uring`, `xdp`).

| Result | Source | Where measured |
|---|---|---|
| Loss 0% / 50% / 90% at 0.5× / 2× / 10×, all counted; queue wait about 30–40 ms vs about 700 ms with `--overload block`; RSS about 16–18 MB | core/README.md *Overload semantics* | Laptop |
| `adsb-live` keeps up to: ≥ 2 M frames/s without publishing; about 300k frames/s with one datagram per update (`--batch-us 0`); 1 M frames/s with batching while busy (queue wait p99 24 µs); 4.4% dropped and counted at 2 M frames/s | core/README.md | Laptop, with `adsb-beast-serve` as load source; the exact commands for these throughput points are not in the docs. **Benchmark host** (the lab `core` step runs `check-overload.sh`) |

---

## Deterministic simulation

```bash
cd core
cmake --preset release && cmake --build --preset release -j
./build/release/tools/adsb-dst --seeds 40000 --start 1                       # quick worlds (the default profile)
./build/release/tools/adsb-dst --profile deep --seeds 5000 --start 1          # larger worlds
./build/release/tools/adsb-dst --seed N --trace                               # replay one seed, every event
```

Prints totals per recovery path and a `sweep hash` that must be equal across compilers for the same seeds. A failure prints the seed, its world and the replay command. `--threads T` sets the worker count; `--time-limit S` and `--keep-going` bound long sweeps.

**CI:** job `dst` builds `adsb-dst` with GCC 14 and Clang 18 and sweeps 40,000 new seeds (`--start` = run number × 1,000,000) with both; the two `sweep hash` lines must match. Nightly (`dst-nightly.yml`, 07:17 UTC): `--profile quick --seeds 100000000 --start <run number × 1e8> --time-limit 1500 --keep-going`, then the same with `--profile deep --time-limit 900` (CI limit 50 min).

| Result | Source | Where measured |
|---|---|---|
| 200,000 quick and 5,000 deep worlds pass, about 1,500 and 70 seeds/s on 8 threads; four subscriber defects found and fixed | core/README.md *How correctness is checked* | Laptop (throughput only; correctness results do not depend on the machine) |

---

## Gateway and the browser map

### Tests

```bash
cd gateway && node --test test/*.test.mjs && cd ..
gateway/scripts/check-gateway.sh core/build/release
```

`node --test test/` (a directory) fails in Node 22: pass the files. `check-gateway.sh` (26 checks): the C++ publisher over multicast with 1% loss and a 2,048-message ring; gateways that keep up, lose bursts of 4,000 datagrams, or join late; a normal and a slow WebSocket client; a publisher restart. Every gateway book and client table must equal the publisher's book. **CI:** job `gateway` (`node --test --test-timeout 60000 test/*.test.mjs`, then `FEED_IFACE=127.0.0.1 ../gateway/scripts/check-gateway.sh build/gw` from `core/`).

### Live map

Use the [dashboard launch guide](bench/group05/README.md#launch) for the
map on port 8001. The gateway exposes [statistics](http://127.0.0.1:8080/gateway/stats)
and the map WebSocket at `ws://127.0.0.1:8080/gateway/map/ws`.
[IQ Workbench replay](bench/iq-gui/USER_GUIDE.md#open-the-workbench-in-the-dashboard)
starts a separate local gateway on an automatically assigned port.

Browser stand-in with latency (gateway/README.md): `node gateway/bin/adsb-ws-client.mjs` (`--slow-ms N` for a slow client, `--window N` for flow control).

| Result | Source | Where measured |
|---|---|---|
| Publish → gateway book p50 40 µs; publish → Node WebSocket client p50 95 µs, p99 about 2 ms (200 aircraft, 10×) | gateway/README.md *Measured* | Laptop, load 5–12, medians varied 10× between runs. **Benchmark host** |
| Slow client (3 ms per frame): > 1 s behind without flow control (max 18.6 s), p50 19–25 ms with window 8 | gateway/README.md | Laptop |
| Archived Fall 2025 map benchmark, 150 aircraft, markers 0 m from the latest position, one render 8 ms; 3D globe about 4 ms per update | gateway/README.md | Laptop, built-in browser pane. Render-to-pixels time is not measured |

---

## Group 09 dashboard demo

The [launcher](bench/group05/README.md#launch) stages the original Spring 2025
Cesium viewer by Group 05 in `core/build/spring-dashboard-bundle/` and
connects Group 09’s track feed. Use the [manual setup](bench/group05/README.md#manual-setup-and-test-flight)
to prepare a separate copy and generate a Chicago test flight.

## Before/after benchmark against the Fall 2025 system

Runs the Fall 2025 pipeline as delivered (from the git tag `fall2025-final`, extracted by `bench/legacy/extract-fall2025.sh` into `bench/legacy/fall2025/`), then the new pipeline, on the same synthetic traffic through readsb v3.16.21, in Docker (bench/legacy/README.md):

```bash
bench/legacy/run.sh                                   # 50, 200, 1000, 3000 aircraft, 120 s each, both systems
SCENARIOS="50 200" DURATION=60 bench/legacy/run.sh    # quick run
SCENARIOS="50 200 1000 3000 6000" bench/legacy/run.sh # adds the 6,000-aircraft run
```

| | |
|---|---|
| Runtime | About 25 minutes for the default sweep |
| Disk | About 2 GB free; image `legacy-bench:latest` |
| Output | `bench/results/legacy-baseline/report.md`, `environment.json`, `n<N>/{summary.txt,metrics.json,new_pipeline.txt}` (overwrites the committed results; set `RESULTS_DIR` to write elsewhere) |
| Options | `KEEP_RAW=1` keeps raw logs in `bench/legacy/out/`; `FALL2025_REF=<ref>` measures another ref (only on purpose) |

Check the report's host-stall warning first: if the core replay's release lag p99 is above 1 ms, the tails of both systems are unreliable.

| Result (medians, 50–3,000 aircraft) | Source | Where measured |
|---|---|---|
| Frame → map in the browser (est.): Fall 2025 1.10–1.59 s, new 69–88 ms | bench/results/legacy-baseline/README.md | Laptop, Docker. **Benchmark host** |
| Frame → WebSocket at the browser 4.8–30 ms (mostly readsb's output buffering) | same | Laptop |
| Positions that reach the map 17% → 76–78%; map error 461–540 m → 66–69 m | same | Laptop (machine-independent in structure) |
| Tails: new pipeline p99 1.3–3.1 s at 1,000/3,000 aircraft, host stalls detected | bench/results/legacy-baseline/report.md | Laptop, **unreliable**. The sweep also predates the overload work (it ran `adsb-live` with one datagram per update). **Benchmark host** |

### Decoder vs readsb, position by position

```bash
bench/legacy/compare-positions.sh 1000 60 7           # AIRCRAFT SECONDS SEED (default 300 90 5)
FIX=1 bench/legacy/compare-positions.sh 1000 60 7     # new decoder with single-bit repair
# real traffic: one hour of the professor's capture at 1x (keep the machine awake, lid open)
core/build/release/tools/adsb-beast-import CAPTURE.beast -o eve.adsbrec --receiver 41.878,-87.647 --from 7.4 --hours 1
REC=eve.adsbrec RECEIVER=41.878,-87.647 FIX=1 bench/legacy/compare-positions.sh
python3 bench/legacy/compare_positions.py bench/legacy/out/positions-eve-fix --window 30:3600
core/build/release/tools/adsb-decode eve.adsbrec --fix -o eve.jsonl
python3 bench/legacy/compare_fields.py bench/legacy/out/positions-eve-fix eve.jsonl --window 30:3600
```

About a minute plus the duration, in the bench image. Output: `bench/legacy/out/positions-n<N>/summary.txt` (`positions-n<N>-fix/` with `FIX=1`). Expected at 1,000 aircraft, 60 s, seed 7: new decoder 84,495 positions vs readsb `MSG,3` + `MSG,2` 84,797 (0.36% fewer), 0 unexplained differences; with `FIX=1`, 0.9994 of readsb's positions.

The committed `report.md` predates the change that counts readsb's surface positions (`MSG,2`) in the decoder comparison; a rerun updates it.

---

## Replay and IQ into Group 24 PostgreSQL

Group 24's converter accepts our offline demodulator's Beast output directly.
For an existing `.adsbrec`, export one receiver line first. This passes decoded
message bytes, 12 MHz radio ticks and the signal byte in recording order. Use
separate conversions for independent receiver clocks. TrackUpdate multicast
and WebSocket messages carry track state and are a different interface.

From this repository's root, with Python 3, CMake, Ninja and a current C++20
compiler available:

```bash
run=$(mktemp -d /tmp/adsb-group24.XXXXXX)
python3 -m venv "$run/venv"
source "$run/venv/bin/activate"
python -m pip install pyarrow==22.0.0 psycopg2-binary
git clone https://github.com/AadyanthRao/IE421_ADSB_DB.git "$run/group24"
git -C "$run/group24" checkout 5d6e62636cffc9cdd92f693c209b1a7f7e6702db
cmake -G Ninja -S core -B "$run/core" -DADSB_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build "$run/core" --target adsb-synth adsb-iqsynth adsb-demod
cmake -G Ninja -S "$run/group24/converter" -B "$run/group24/build" -DG19_CORE="$PWD/core"
cmake --build "$run/group24/build" --target beast2parquet
tools="$run/core/tools"
converter="$run/group24/build/beast2parquet"
start=2026-12-15T18:00:00.123456789Z

"$tools/adsb-synth" -o "$run/demo.adsbrec" --beast "$run/reference.beast" \
  --aircraft 20 --duration 10 --seed 3 --receiver 41.878,-87.647
python core/scripts/adsbrec-to-beast.py "$run/demo.adsbrec" "$run/replay.beast"
cmp "$run/reference.beast" "$run/replay.beast"
"$converter" "$run/replay.beast" -o "$run/replay-pq" --start "$start" \
  --receiver 41.878,-87.647 --raw --ticks
python core/scripts/check-group24.py "$run/replay.beast" "$run/replay-pq" \
  --start "$start" --expected-drops 10

"$tools/adsb-iqsynth" -o "$run/weak" --aircraft 150 --duration 10 --tail 1 \
  --seed 21 --noise-figure 22
"$tools/adsb-demod" "$run/weak.sigmf-meta" --weak-bits 0 --beast "$run/weak-base.beast"
"$tools/adsb-demod" "$run/weak.sigmf-meta" --beast "$run/weak.beast"
python core/scripts/iq-score.py "$run/weak.sigmf-meta" "$run/weak-base.beast"
python core/scripts/iq-score.py "$run/weak.sigmf-meta" "$run/weak.beast"
"$converter" "$run/weak.beast" -o "$run/weak-pq" --start "$start" --raw --ticks
python core/scripts/check-group24.py "$run/weak.beast" "$run/weak-pq" --start "$start"
ADSB_BUILD="$run/core" python -m unittest discover -s core/scripts -p test_adsbrec.py
```

Replay produced 772 wire frames and 762 Parquet messages. Group 24 rejected
five bad CRCs and five unconfirmed Address/Parity frames. The weak IQ fixture
produced 1,234 messages with weak-bit recovery enabled, all of which converted.
Against SigMF truth, matches increased from 1,136 to 1,223, while the 11
unmatched DF11 outputs remained. The verifier checks ordered retained
payloads, ticks, signal bytes, event times and DF17 ICAO identity.
The same 762 replay and 1,234 weak-IQ rows were verified after loading into
disposable PostgreSQL 17 databases, including the expected microsecond timestamps.

For a disposable database, run the following in the same shell with
PostgreSQL server and client binaries on PATH:

```bash
mkdir "$run/socket"
initdb -D "$run/pgdata" -A trust --no-locale
pg_ctl -D "$run/pgdata" -o "-h '' -k $run/socket" -l "$run/postgres.log" -w start
trap 'pg_ctl -D "$run/pgdata" -w stop' EXIT
for name in replay weak; do
  createdb -h "$run/socket" "$name"
  dsn="dbname=$name host=$run/socket"
  python "$run/group24/db/load_parquet.py" "$run/$name-pq" --init --dsn "$dsn"
  drops=0
  if [ "$name" = replay ]; then drops=10; fi
  python core/scripts/check-group24.py "$run/$name.beast" "$run/$name-pq" \
    --start "$start" --expected-drops "$drops" --dsn "$dsn"
done
```

**Time and provenance.** The demo uses a synthetic first-frame time. For real
captures set `--start` to the first exported frame's verified UTC time. If an
IQ recording provides sample-zero UTC and a continuous calibrated clock, use
the first Beast frame's sample-relative tick offset to derive that anchor.
Group 24 calculates relative event time from the Beast radio clock, clamps
small backwards steps to the latest event time and applies its own wrap/reset
policy. A recording's host receive clock and upstream repair flags remain in
`.adsbrec`. Beast cannot represent them, and Group 24's `corrected` column only
records corrections made by that converter. Keep the original input and
capture metadata. Parquet stores nanoseconds and PostgreSQL stores
microseconds. Use `ORDER BY msg_id` for ingestion order. For a live smoke
test, Group 24's `live/pi_ingest.py` can connect to `adsb-beast-serve`, but its
rotation uses wall-clock receipt time. Use the offline path for historical
event times. When appending to an existing test database, Group 24's
`--id-offset` avoids reusing message IDs.

For the recorded Beast TCP → Group 24 ingestion → PostgreSQL → Group 09
dashboard reproduction, see the [database-backed demo](bench/group05/POSTGRES.md).

**Existing work reused.** Aadyanth Rao and Aryan Patel's
[Group 24 repository](https://github.com/AadyanthRao/IE421_ADSB_DB/tree/5d6e62636cffc9cdd92f693c209b1a7f7e6702db)
supplies `converter/src/beast2parquet.cpp`, `db/schema.sql`,
`db/load_parquet.py`, and `db/post_load.sql`; `live/pi_ingest.py` and
`tests/test_pipeline.py` were consulted. The inspected revision has no
top-level license grant. This integration invokes their separate checkout
and does not copy its implementation. Their decoder gitlink pins this
repository at `af48290cf0db3b73d3a6ef1d30379ea75f6ca983`; their FlightAware
`dump1090-fa` reference pins `465e06330372ab0586a6a5063c66b60a8750f2b6`
and is not built or used here. Group 24’s CMake option
`G19_CORE` selects the Group 09 decoder, validated against baseline `f5f5e77`. Ryan Santosh's recording,
Beast and decoder paths, and the team's RF improvements, supply the wire data.
The wire and file contracts were checked against `core/include/adsb/ingest/beast.hpp`,
`beast_import.hpp`, and `core/include/adsb/record/recording.hpp`. See
[`NOTICE`](NOTICE) and [Apache-2.0](LICENSE) for this checkout.

**New contribution.** Aniket Shandilya's integration adds the offline
recording export, conversion checks and demonstration with AI-assisted
development. See the [dashboard credits](bench/group05/README.md#existing-work-reused)
for the original Group 05 source, pinned version and reuse terms, and
[the PostgreSQL integration](bench/group05/POSTGRES.md) for the query path.

---

## Live ingest against readsb

```bash
bench/live/run.sh
```

Builds the bench image (readsb + toolchain; `BUILD_TIMEOUT`, default 900 s, where `timeout` exists), then runs `bench/live/smoke.sh` inside it: 60 s of 300 synthetic aircraft through readsb's Beast output into `adsb-live` (one connection, no parse errors, nearly every frame recorded, no phantom tracks, nearly every aircraft tracked, replay of the recording matches), then readsb is killed and restarted and `adsb-live` must reconnect. Output: `bench/live/out/summary.txt` and `bench/live/out/build.log`. Needs Docker and the same disk as the before/after benchmark. **CI:** job `live-ingest` (CI limit 25 min).

With a real receiver (SETUP.md §5):

```bash
core/build/release/tools/adsb-live --host PI_ADDRESS --port 30005 --record /tmp/live.adsbrec --receiver 40.0392,-88.2781
```

---

## Synthetic IQ, demodulator, IQ live, A/B arbitration, carrier frequency

CI job `iq` builds pinned readsb and the IQ tools, then runs four scripts. To do the same:

```bash
git clone --depth 1 --branch v3.16.21 https://github.com/wiedehopf/readsb.git /tmp/readsb
make -C /tmp/readsb -j"$(nproc)" RTLSDR=no         # Linux; needs libncurses-dev zlib1g-dev libzstd-dev
cd core
scripts/check-iq.sh build/release /tmp/readsb/readsb       # generator, scored with readsb
scripts/check-demod.sh build/release /tmp/readsb/readsb    # our demodulator (readsb optional)
scripts/check-iq-live.sh build/release                     # adsb-live --iq
scripts/check-carrier.sh build/release                     # transponder frequency method
scripts/check-sic.sh build/release                         # offline interference cancellation
```

`check-iq.sh` needs readsb. `check-demod.sh` without readsb runs only the absolute checks. A 2.4 MS/s `cu8` recording is 4.8 MB per second (a 30 s scene is about 144 MB).

### Synthetic IQ generator

For the [Workbench comparison of C++ and MATLAB](bench/iq-gui/GENERATOR_COMPARISON.md), use a fixed schedule across generators. When comparing receivers, give each one the same SigMF pair. Record the C++ `--min-snr` cutoff because it changes which messages enter the recording and the score.

```bash
./build/release/tools/adsb-iqsynth -o /tmp/scene --aircraft 150 --duration 30          # /tmp/scene.sigmf-data + .sigmf-meta
./build/release/tools/adsb-iqsynth -o /tmp/scene12 --rate 12e6 --format cf32 --ppm 1.5 --reflector 40.06,-88.25,250,6
python3 scripts/iq-score.py /tmp/scene.sigmf-meta decoded.beast
```

For a paired transmit-antenna test, keep the same seed and geometry.
The low SNR cutoff retains the same transmissions in both truth files.

```bash
for mount in bottom top; do
  ./build/release/tools/adsb-iqsynth -o "/tmp/tx-$mount" --seed 421 --max-range 20 \
    --aircraft 80 --duration 6 --tail 1 --format cs16 --full-scale -43 \
    --omni --noise-figure 15 --min-snr -100 --tx-antenna "$mount" --tx-shadow 20
done
```

Compare `adsb:tx_antenna_gain_db` and `adsb:power_dbm` in the SigMF
annotations. The generator test checks that changing the mount affects
the IQ samples and received power while keeping the payload, arrival
time, and Doppler fixed.

With these settings, the top mount reduced median direct-path power by
20 dB relative to the belly mount. Each file contained 1,949 DF17
transmissions. These counts use `iq-score.py --df 17` against SigMF truth
and the stock [MATLAB receiver adapter](bench/matlab/README.md).

| Transmit mount | C++ matched | readsb v3.16.21 matched | MATLAB R2025b matched |
|---|---:|---:|---:|
| Belly | 1,814 | 1,804 | 1,771 |
| Top | 508 | 431 | 308 |

| Result (150 aircraft, 10 s, 2.4 MS/s, readsb v3.16.21) | Source | Where measured |
|---|---|---|
| Clean messages at 15–30 dB SNR: 98.8% decoded, timestamps within 0.66 samples (0.28 µs); 7–11 false decodes per 10 s, never a DF17 | core/README.md *Synthetic IQ* | Machine-independent (output is byte-identical on every platform) |
| 40 ppm, DC offset, IQ imbalance ≥ 97%; strong multipath 48%; ground traffic < 5 km 3/488 at high gain, 483/488 at low gain | same | Same |

Never transmit these files over the air.

#### Terrain shadowing

From `core/`, make two local elevation grids and decode the same traffic
with each. The ridge grid raises one row from 230 m to 1,200 m MSL.

```bash
mkdir -p build/terrain-demo
python3 - <<'PY'
from pathlib import Path

out = Path("build/terrain-demo")
header = "ncols 81\nnrows 81\nxllcorner -89.291\nyllcorner 39.027\ncellsize 0.025\n"
for name, peak in (("flat", 230), ("ridge", 1200)):
    rows = [" ".join([str(peak if row == 34 else 230)] * 81) for row in range(81)]
    (out / (name + ".asc")).write_text(header + "\n".join(rows) + "\n")
PY
for scene in flat ridge; do
  base="build/terrain-demo/$scene"
  build/release/tools/adsb-iqsynth -o "$base" --terrain "$base.asc" \
    --aircraft 75 --duration 2 --max-range 45 --seed 421 --tail 1 --min-snr -100
  build/release/tools/adsb-demod "$base.sigmf-meta" --beast "$base.beast"
  python3 scripts/iq-score.py "$base.sigmf-meta" "$base.beast" --df 17 --clock-metrics --json
done
```

All 869 direct paths were covered. The ridge added loss to 130 of them,
up to 38.56 dB, while the flight schedule and nominal arrival times
stayed the same. C++ matched 553 of 614 DF17 replies on the flat recording
and 495 on the ridge recording. The [full MATLAB-language receiver](bench/matlab/RECEIVER_ANALYSIS.md#improved-receiver-profiles)
matched 554 and 494 in GNU Octave 9.4. Both receivers had zero unmatched
DF17 across the two recordings.
These counts describe a synthetic obstruction. For site-specific tests,
retain the raster and check simulated flight clearance against it.

#### Grid resolution and two ridges

Run from `core/` with the Release tools built. The study samples the same
two triangular ridges at each raster spacing. Their crests reach 900 m
and 1,200 m MSL, about 15 km and 32 km north of the receiver. A half-cell northward shift
at the coarsest spacing tests sensitivity to grid alignment. The flat and
single-ridge controls isolate the effect of each ridge.

```bash
python3 scripts/terrain-study.py build/release --seed 421 --out build/terrain-study-421
python3 scripts/terrain-study.py build/release --seed 424 --out build/terrain-study-424
```

Each run retains the rasters, IQ, SigMF, Beast files and scores. It verifies
full terrain coverage and pairs transmissions by aircraft, payload and
transmit time, checking that arrival coordinates in samples and Doppler
agree. Ground traffic and ground reflections are disabled to isolate
direct-path attenuation. The error below is the per-transmission absolute
loss difference against the finest grid, using the same seed.

| Two-ridge grid | Seed 421 p99 difference | Seed 421 DF17 matches / 630 | Seed 424 p99 difference | Seed 424 DF17 matches / 638 |
|---|---:|---:|---:|---:|
| 0.025° | 21.40 dB | 573 | 29.16 dB | 574 |
| 0.025°, shifted north 0.0125° | 19.74 dB | 552 | 14.31 dB | 576 |
| 0.0125° | 13.00 dB | 553 | 4.08 dB | 561 |
| 0.00625° | 5.42 dB | 552 | 1.62 dB | 557 |
| 0.003125° | 2.80 dB | 549 | 0.92 dB | 557 |
| 0.0015625°, reference | — | 543 | — | 557 |

There were 886 and 887 covered direct paths, respectively, with zero
unmatched DF17 across the study. In seed 421 the half-cell shift moved the
matched count from 573 to 552 at the same resolution. Narrow ridges need
a resolution and alignment check before their modeled loss is used to
compare receivers.

On seed 421, the [full MATLAB-language receiver](bench/matlab/RECEIVER_ANALYSIS.md#improved-receiver-profiles)
in GNU Octave 9.4 matched 592 on flat terrain, 575 on the coarse grid, 555 on the
shifted coarse grid and 546 on the finest grid. It had zero unmatched DF17 in
the four runs. The second receiver showed a similar sensitivity to alignment.

On the finest grid, 46 paths in seed 421 and eight in seed 424 had
positive loss in both single-ridge runs. The far ridge increased loss
relative to the near ridge on 12 paths in seed 421 and zero in seed 424.
For every path, the two-ridge loss equaled the larger of the two
single-ridge losses to the 0.001 dB precision of SigMF. The current model
selects one dominant obstruction per ray. These comparisons characterize
the simulator's sensitivity to its inputs, using its finest grid as a
relative reference.

### Demodulator

For a separate receiver implementation, see the [MATLAB comparison harness](bench/matlab/README.md).

```bash
./build/release/tools/adsb-demod /tmp/scene.sigmf-meta --beast /tmp/scene.beast
python3 scripts/iq-score.py /tmp/scene.sigmf-meta /tmp/scene.beast
```

`adsb-demod` prints its throughput (ns per sample, × real time) on stderr.

| Result | Source | Where measured |
|---|---|---|
| Messages vs readsb: busy 6,332 / 6,257; weak signals 1,136 / 1,029 (+10%); impairments 2,462 / 2,391; multipath 1,364 / 1,134; starts within 0.14 samples (readsb 0.54) | core/README.md *Demodulator* | Machine-independent (readsb varies ~0.5% run to run) |
| Speed, one thread, 2.4 MS/s, 40 s busy: 6.07 ns/sample (69× real time); readsb 5.35 ns on the same laptop | same | Laptop (A/B alternated, medians). **Benchmark host**; the plan's target is ≤ 10 cycles/sample on AVX2: `bench/lab/run.sh` step `demod` (cycles from `perf stat`) |

### Real IQ demodulator comparison

Run from the repository root with a raw 2.4 MS/s capture and the pinned
readsb binary built above. Keep captures and run output under an ignored
directory or outside the repository.

```bash
python3 core/scripts/compare-iq.py /path/to/capture.iq \
  --format sc16q11 --demod core/build/release/tools/adsb-demod \
  --readsb /tmp/readsb/readsb --start 0 --duration 60 \
  --out core/build/real-iq/first-minute
```

Use `cu8` for unsigned 8-bit samples, `cs16` for full-scale signed 16-bit
little-endian samples, and `sc16q11` for signed Q11 samples stored in 16-bit
little-endian words. If the C++ build lacks `sc16q11`, the comparison uses
`cs16` for C++ on the same words and records the fallback. Signal bands
always use the readsb signal byte. The harness adds half a second of silence
at either end of readsb's input to start and flush its local TCP output,
and verifies the sample and message totals in readsb's log. It uses
`--no-fix --net-verbatim` so readsb forwards all accepted, uncorrected
frames, including first replies its ordinary output can suppress. The
reported clock alignment accounts for the leading padding.

The output directory must be new. `comparison.json` includes the source
window, decoder commands, Beast timestamp alignment, and counts overall,
by downlink format, and by reference signal band. `comparison.md` contains
the report table. Each frame on either side can match once. The default
gate is 90% of **readsb's frames recovered**.
Candidate-only frames can be genuine extra decodes, timing differences, or
incorrect decodes. The command exits 1 below the gate and 2 if it cannot
verify the run or align the timestamps.

Omit `--duration` to read through the end of the file. Use separate output
directories for additional windows. For a third
implementation, pass `--matlab-beast FILE` with the Beast output from the
[MATLAB adapter](bench/matlab/README.md) on the exact same unpadded IQ window.
The DF17 report includes how many readsb frames both receivers matched and
how many only one did. If readsb emits no DF17 frames, the MATLAB row
reports any MATLAB-only DF17 frames and leaves the recovery rate blank.

#### November 30 real IQ results

The project's ADS-B capture receiver is the **HamGeek ADI Pluto+ 70 MHz–6 GHz
SDR**, with an AD936x RF transceiver and XC7Z020 FPGA. The ADS-B recording
uses a non-USB path. The supervisor's ATSC calibration notes specify RX2 for
that measurement. The receiver's live output protocol and connection
details still need confirmation. [Project SDR listing](https://www.aliexpress.us/item/3256808887083049.html) · [ATSC calibration notes](README_UPDATES.md#227-ideas-from-the-discussion-of-2026-12-02)

The supervisor's `rx2_20261130_192146.sc16` contains 1,939,079,168
SC16Q11 samples at 2.4 MS/s (807.95 seconds). SHA-256
`f1c278a770431466d94d165d0aee11f40366fae85bd7d6f0ba0c4a66a78c0525`.
The run used the C++ demodulator from `b60ebe1` with its default settings,
readsb v3.16.21 (`3219318`), and exact payloads matched within four input
samples (1.67 µs) after fitting a constant clock offset. Each window starts
with fresh decoder state and also appears in the full recording.

| Window (s) | readsb | Matched | readsb only | C++ only | readsb frames recovered |
|---|---:|---:|---:|---:|---:|
| Full recording | 335,768 | 321,722 | 14,046 | 39,632 | 95.82% |
| 0–60 | 23,556 | 22,690 | 866 | 2,672 | 96.32% |
| 240–300 | 24,803 | 23,813 | 990 | 2,935 | 96.01% |
| 480–540 | 24,799 | 23,852 | 947 | 2,986 | 96.18% |
| 720–780 | 25,360 | 24,278 | 1,082 | 3,121 | 95.73% |

Across the full file, C++ recovered 98.42% of DF17 (76,877 of 78,113)
and 88.00% of DF11 (56,039 of 63,684). The lowest readsb signal band
(Beast bytes 0–15) contained 12,518 of the 14,046 reference-only frames.
The signal byte is readsb's reported level, distinct from SNR. Tightening
the match tolerance to one sample retained 321,650 of the 321,722 matches.
With C++ weak-bit flips disabled, the same reference contained 320,254
matches overall (95.38%) and 75,750 DF17 matches (96.97%).

Of the 7,645 readsb DF11 frames with no exact C++ match, 7,182 were in
readsb's lowest signal band. Pairing the unmatched outputs one-to-one by
aircraft address and time within the same four-sample tolerance found
3,546 pairs with different payloads. All differences were confined to the
seven parity bits that carry the interrogator code, and 3,261 pairs differed
by a single bit. The comparison cannot establish which code was transmitted.
readsb also emitted 106 DF11 frames with codes 80–127, outside the C++
demodulator's accepted range. These observations leave the exact-payload
score at 88.00% for DF11.

This recording clears the 90% readsb-relative target. The result is a
measurement on one capture and the C++-only count is unverified by an
independent ground truth. See the [real IQ MATLAB comparison](bench/matlab/README.md#real-iq-comparison)
for the first-minute DF17 overlap.

### IQ into the live pipeline

```bash
./build/release/tools/adsb-live --iq /tmp/scene.sigmf-meta --record /tmp/iq.adsbrec        # paced like a receiver (--iq-speed 1)
./build/release/tools/adsb-iqsynth --data - --no-meta | ./build/release/tools/adsb-live --iq - --iq-format cu8 --iq-speed 0
```

| Result (100 aircraft, `check-iq-live.sh`) | Source | Where measured |
|---|---|---|
| Unpaced: exactly the frames `adsb-demod` finds (3,545), from a file and from stdin | core/README.md *IQ into the live pipeline* | Machine-independent |
| Last sample → track state, 1.7 / 6.8 / 27.3 ms blocks: p50 1.2 / 5.2 / 20 ms, p99 2.1 / 9.2 / 37 ms | same | Laptop, paced file replay. **Benchmark host** for repeatability |
| 100× real time, 4 buffers: 77% of blocks dropped and counted | same | Laptop (depends on demodulator speed) |

On real IQ (the professor's capture of 2026-11-30, SC16Q11 at 2.4 MS/s; local only, not in the repository):

```bash
python3 core/scripts/iq-latency.py core/build/release rx2_20261130_192146.sc16 --format sc16q11 --seconds 120 --rounds 3 --out /tmp/iqlat
```

| Result (first 120 s, about 430 frames/s, 3 alternating rounds) | Source | Where measured |
|---|---|---|
| Last sample → feed datagram sent (`--batch-us 0`), 1.7 / 6.8 / 27.3 ms blocks: p50 1.09 / 4.56 / 16.0 ms (round to round within 0.03 ms), p99 1.98 / 8.40 / 29.5 ms | core/README.md *IQ into the live pipeline* | Laptop (M2, load 2–3). **Benchmark host**: lab step `iqlatency` |
| Model, half a block + one block's demodulation at the unpaced speed (32.5 ns/sample, 12.8× real time): 0.99 / 3.95 / 15.8 ms | same | Laptop |
| Subscriber, publish → applied: p50 73–83 µs | same | Laptop, loopback |
| p99.9 / max in runs without a host stall: 4.1 / 26, 11.4 / 36, 30.7 / 51 ms; one 4,096-block run stalled 50 ms and dropped 24 of 70,313 blocks | same | Laptop: host-bound, not the pipeline's |
| Frames: 51,354 in every run without a dropped block, equal to the unpaced run; subscriber's book equal to the publisher's in all 9 runs | same | Machine-independent (frames) |

### A/B arbitration

```bash
cd core
scripts/check-ab.sh build/release
./build/release/tools/adsb-synth -o /tmp/ab.adsbrec --aircraft 300 --duration 60 --lines 2 --outage 1:20:40
./build/release/tools/adsb-replay /tmp/ab.adsbrec --arbitrate
```

`check-ab.sh`: 22 checks (replay against ground truth, outages, two Beast servers into `adsb-live` with replay of the run, two IQ receivers against an independent count). **CI:** job `ab`. Cost per frame: `bench_arbiter.cpp` in the `bench` preset (`adsb_bench --benchmark_filter=Arbiter`).

| Result | Source | Where measured |
|---|---|---|
| Two IQ receivers (NF 20 dB): 744 copies matched exactly, union 1,138 frames, 16% more than the better line (979); line B's +20 ppm recovered as +20.000 ppm | core/README.md *A/B line arbitration* | Machine-independent |
| About 25 ns per frame | same | Laptop. **Benchmark host** |

### December 8 paired capture

The professor's simultaneous December 8 archive has two equal-length 1090 MHz IQ members. Each member is 11,243,356,160 bytes (2,810,839,040 complex SC16Q11 samples at 2.4 MS/s, about 19 min 31 s). The receiver is the second Pluto+. For the comparison below, the two streams were decoded independently at their native sample rate.

| Quantity | Result |
|---|---:|
| RX1 DF17/18 outputs | 126,937 |
| RX2 DF17/18 outputs | 90,390 |
| Exact copies present on both channels | 52,682 |
| Deduplicated DF17/18 events | 164,645 (+29.7% relative to RX1) |
| Distinct DF17 ICAO addresses in the union | 230 (RX1 215, RX2 157) |
| Held-out relative RF clock-fit residual, p99 | 0.097 µs |

To compare, use the same time window and sample format on both members. Decode each with `adsb-demod --format sc16q11 --rate 2400000 --beast OUTPUT.beast`. Preserve each frame's receiver line and sample-clock time. Fit the relative offset and drift from identical DF17/18 payloads and validate on held-out anchors. Deduplicate one-to-one by exact payload within a 20 µs window after alignment. The offline matcher and C++ `adsb-replay --arbitrate --arb-window-us 20` agreed when given the same aligned two-line DF17/18 recording. A 5 µs offline window yielded the same counts on this capture. The decodes reflect propagation and the receiver configuration. The yield difference alone cannot measure channel hardware quality.

### Offline A/B IQ diversity

The A/B arbiter combines frames after decoding. This study also combines
two aligned sample streams before decoding, then adds new DF17 frames to
the union of the individual decodes. Each channel is centered and scaled
by its block median magnitude. The default combines those normalized
magnitudes by root-mean-square. The fused SigMF file carries magnitude.
Use the original complex channels for carrier estimation and cancellation.

From the repository root, with NumPy and two 2.4 MS/s SC16Q11 clips that
start on the same sample and have the same length:

```bash
out=core/build/iq-diversity
mkdir -p "$out"
python3 core/scripts/iq-diversity.py combine RX1.sc16q11 RX2.sc16q11 \
  --format sc16q11 --rate 2400000 -o "$out/fused"
core/build/release/tools/adsb-demod RX1.sc16q11 --format sc16q11 --rate 2400000 \
  --weak-bits 0 --beast "$out/rx1.beast"
core/build/release/tools/adsb-demod RX2.sc16q11 --format sc16q11 --rate 2400000 \
  --weak-bits 0 --beast "$out/rx2.beast"
core/build/release/tools/adsb-demod "$out/fused.sigmf-meta" --weak-bits 0 --beast "$out/fused.beast"
```

For an independent decode of the fused magnitude in MATLAB:

```matlab
addpath('bench/matlab');
r = preambleStudyReceiver('soft', true, 1, 'sequence-and-repair', true, true);
decodeSigmf('core/build/iq-diversity/fused.sigmf-meta', 'core/build/iq-diversity/fused.matlab.beast', r);
```

```bash
python3 core/scripts/iq-diversity.py supplement "$out/rx1.beast" "$out/rx2.beast" \
  "$out/fused.beast" --confirm "$out/fused.matlab.beast" -o "$out/supplemented.beast"
```

The supplement command compares exact DF17 payloads within 20 Beast ticks
(four input samples). It retains the independent A/B union, preferring Rx1
for duplicates, and appends new events from the fused decode. Omitting
`--confirm` includes fused candidates from the primary decoder alone.

On three 10-second windows near the start, middle, and end of the December 8
dual-channel capture, the independent C++ union contained 4,315 DF17
replies. Energy combining added 400 candidates. C++ and MATLAB agreed on
375 candidates on the fused waveform. Of these, 212 were absent from all
four individual C++ and MATLAB channel decodes. The two decoders share the
same recording, so this is cross-decoder agreement on real IQ.

On synthetic weak and multipath scenes with two IQ seeds each, energy
combining raised truth matches from 968 to 1,330 of 6,910. All outputs in
both comparisons matched truth. The three-second independent-noise control
emitted zero frames. In the seed-451 weak scene, the aligned channels added
95 truth matches. A one- or two-sample relative delay removed that gain.
Check alignment before combining. Continue to use the individual decodes
for the baseline feed and run diversity as an optional offline pass.

### December 9 skyline pilot

The reported skyline session comprises roughly 200 GB of paired IQ in timestamped chunks and a roughly three-hour video. The local RF pilot used the first matched pair, two 1 GB SC16Q11 files at 2.4 MS/s. That is 104.17 s per channel. The video preview runs about 3 h 17 min. Use a matching interval and record its actual offsets. The common filename start is a provisional timestamp reference.

| Quantity in the pilot pair | Result |
|---|---:|
| Unique-payload RF timestamp anchors within four input samples | 4,230 of 4,251 |
| Relative RF timestamp residual among those anchors, p99 | 83.3 ns |
| Independent C++ DF17 union | 22,183 |
| C++ magnitude-diversity additions | 1,584 candidates |
| Replayed tracks with position fixes | 115 |

Use the [offline diversity commands](#offline-ab-iq-diversity) with the matched pair and omit `--confirm` to repeat the unconfirmed candidate tally. Convert the supplemented Beast stream to `.adsbrec` with `adsb-beast-import` and use `adsb-decode` to produce per-frame fields for track/CPR processing. Preserve the single-channel baseline when assigning confidence. The pilot did not independently corroborate the added frames.

For video association, verify start times, time scales and the phone capture, presentation and recorder timestamps. Fit camera intrinsics and pose from skyline landmarks with known coordinates. Select a clearly visible, isolated pass with a continuous ADS-B position track and sufficient pixel motion to constrain clock offset. Reserve another pass to test the fit. Report the image-plane residual and timing uncertainty. The pilot has RF alignment, with camera time offset and visual identity still open. [Camera requirements and UI](PROFESSOR_FEEDBACK.md#5-skyline-footage-and-the-spring-2025-ui)

### RF evidence for the skyline demo

Use one time-aligned aircraft pass for the professor's beamforming, RF
ray-trace and receiver-statistics requests. A continuous track and a clear
aircraft view make the display easier to verify. Keep an independent pass for
checking the time, pose and array calibration.

1. **Compare reception on the same IQ interval.** Record the physical
   receiver IDs, antenna coordinates and baseline orientation, channel labels
   such as RX1 and RX2, gain settings, sample clocks and frequency reference.
   Align the original complex streams and calibrate relative delay, phase and
   gain using a known-bearing pass. On the evaluation interval, compare the
   individual channels, frame union, magnitude combining and a coherent
   phase-steered beam. Report SNR and recovery for each path, along with how
   additional decodes were corroborated.
2. **Trace RF paths through the site geometry.** Use the track position at
   the reply time, measured antenna positions and local terrain and
   building geometry where available. Draw the direct path and supported
   reflection candidates. Label the geometry source, path lengths, modeled
   excess delays and propagation assumptions. Where an echo can be resolved,
   compare measured delay or phase with the model. The existing propagation
   generators provide simplified direct and reflected paths. The site-specific
   trace and field comparison are still open. A camera sightline and a
   two-antenna angle-of-arrival constraint are separate layers.
3. **Preserve the evidence before deduplication.** Match the event by exact
   payload and aligned time. Record how many physical receivers supplied IQ
   and how many independently decoded it, with channel IDs and counts for
   both. Keep beam and diversity results separate so a combined decode does
   not imply an individual-channel decode. Two channels on a single Pluto+
   count as one receiver unit. Report SNR in dB using a stated burst and
   noise-window method. Keep measured received carrier frequency in Hz
   separate from Doppler- and receiver-corrected transmitter offset.
4. **Show frequency spread with its sample size.** For the displayed time
   window, include the carrier estimate for the selected reply and the mean
   and sample standard deviation across qualified replies. Include the number
   of estimates, receiver or channel, calibration reference and uncertainty.
   A single estimate has no sample standard deviation. Mark unavailable
   measurements explicitly. The displayed digits should reflect calibration
   and estimator precision.

For the December 9 replay, [the field measurements and survey format](bench/coherent/TRACK_PASS.md#per-reply-rf-evidence)
cover per-reply channel and beam SNR, a known-bearing reference fit, and a
finite horizontal reflector model. The supplied recording has measured SNR;
absolute azimuth and modeled site paths require the installation survey.

The [December 14 replay](bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows)
extends the [synthetic controls](bench/coherent/README.md) to recorded helicopter passes.
Compare the [full-pass RF statistics](bench/group05/README.md#full-pass-rf-statistics)
with the [carrier study](#transponder-carrier-frequency-study-method) for
the distinction between received frequency and corrected transmitter offset.
The [camera fit](README.md#a-missing-helicopter-report-over-chicago) remains provisional.

### Offline coherent diversity and angle of arrival

The [paired IQ study](bench/coherent/README.md) provides commands for
deterministic calibration and decoding comparisons, noise controls, angular
projection tests, and a short-real-capture replay. Its combined Beast output
contains DF17 candidates. The JSON report keeps each channel and beam separate
for corroboration and exact-payload scoring.

### Interference cancellation on real IQ

`adsb-sic` ([method and results](core/README.md#interference-cancellation-offline-adsb-sic)) on the first minute of the November 30 recording, then the planted-reply test on its first 15 s. From `core/`, with the recording in `../prof_data/` (not in Git):

```bash
REC=../prof_data/rx2_20261130_192146.sc16
head -c 576000000 "$REC" | build/release/tools/adsb-sic - --format sc16q11 --erasures \
  --primary m1.pass1.beast --additions m1.added.beast
head -c 144000000 "$REC" > m15s.sc16
build/release/tools/adsb-sic m15s.sc16 --format sc16q11 --donor-csv donors.csv
for db in 3 6 10 15; do
  python3 scripts/sic-plant.py plant m15s.sc16 sc16q11 donors.csv $db planted.sc16 planted.csv
  build/release/tools/adsb-demod planted.sc16 --format sc16q11 --rate 2400000 --beast base.beast
  build/release/tools/adsb-sic planted.sc16 --format sc16q11 --beast sic.beast
  python3 scripts/sic-plant.py score planted.csv base.beast sic.beast
done
```

Measured on an M2 laptop: minute 1 adds 83 frames (84 with `--erasures`, 3 of them solved from the CRC) to 26,079, in 14 s. Planted replies recovered of 475: 59 / 214 / 62 / 0 at 3 / 6 / 10 / 15 dB below their donors, none by `adsb-demod`. Planted replies use addresses `F000xx`, which `--erasures` accepts only when given with `--known` (`tail -n +2 planted.csv | cut -d, -f1 > known.txt`): then 63 / 221 / 63 / 0. `--donor-csv` also reports each donor's carrier fit and how far it was cancelled.

### Three-receiver comparison (Dec 14)

The supervisor's December 14 capture (`20261214T192114.916818175_3rx_4kvideo_helicopters`, not in Git) holds three simultaneous recordings of 288.6 s: `_rx1.dat` and `_rx2.dat` (2,770,337,792 B each; Pluto+ SC16Q11 at 2.4 MS/s, both channels on one clock) and `_RX_RTLSDR1.dat` (1,383,596,032 B; RTL-SDR cu8 at 2.4 MS/s, its own clock, low gain). SHA-256: rx1 `1e2156a7…dce357`, rx2 `4b55bab5…fc72234b`, RTL `d5c1180f…3f360e404d`. [`bench/crosscheck/multi_rx_table.py`](bench/crosscheck/README.md#several-receivers-multi_rx_tablepy) compares every decoding method on every receiver against what the *other* receivers heard. From the repository root, with readsb v3.16.21 built as in [Real IQ demodulator comparison](#real-iq-demodulator-comparison):

```bash
D=prof_data/dec14/20261214T192114.916818175
mkdir -p core/build/dec14
python3 bench/crosscheck/multi_rx_decode.py \
  rx1:sc16q11:${D}_rx1.dat rx2:sc16q11:${D}_rx2.dat rtl:cu8:${D}_RX_RTLSDR1.dat \
  --out core/build/dec14 --readsb /path/to/readsb --jobs 3 > core/build/dec14/table.cmd
# runs adsb-demod --weak-bits 0/1/2, adsb-sic, adsb-sic --erasures, readsb --no-fix
# --net-verbatim and readsb default on each recording (read in place; about
# an hour of CPU, mostly adsb-sic) and prints the table command; the
# table below also restricts the oracle to two methods:
eval "$(cat core/build/dec14/table.cmd) --oracle-methods w1,rsnofix \
  --markdown core/build/dec14/table.md --json core/build/dec14/table.json"
```

Definitions (all after mapping each output onto rx1's clock; times match within 50 µs):

- **Confirmed**: the same payload is in another receiver's output (any method) within 50 µs.
- **Alone, CRC-checked**: a DF11/17/18 frame no other receiver has. *Known aircraft* = its address is in the oracle (addresses of confirmed frames); *new address* is split by how many frames that address has in this output (≥ 5 or < 5).
- **Alone, reply**: an address-parity reply (DF0/4/16/20 altitude, DF5/21 identity) no other receiver has, compared with the oracle's nearest confirmed altitude of that address within 30 s (agrees within 500 ft) or Mode A code within 60 s (equal). *No reference*: no confirmed value nearby, a Gillham or metric altitude, or an address nobody confirmed.
- **Oracle**: built only from confirmed frames of the oracle methods (here adsb-demod default and readsb --no-fix).

Clock maps (from unique DF17 payloads): rx2 = rx1 within 0.07 µs (sd; same clock); RTL = rx1 − 350.3445 ms − 2.04 ppm, residual sd 2.1 µs from 1,821 payloads; readsb's Beast times sit +0.2001 ms from ours on every receiver.

Results (binaries: `adsb-demod`/`adsb-sic` from the release build of 2026-12-19 with PR #83, readsb v3.16.21; 11 s for the table on an M2 laptop):

#### rx1

| Method | Frames | Confirmed by another receiver | Aircraft (confirmed) | Alone, CRC, known aircraft | Alone, CRC, new address ≥ 5 frames | Alone, CRC, new address < 5 frames | Alone, reply agrees | Alone, reply disagrees | Alone, no reference |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| adsb-demod, weak bits 0 | 153,392 | 95,408 (62.2%) | 78 | 15,039 | 1,674 | 42 | 34,231 | 855 | 6,143 |
| adsb-demod, weak bits 1 (default) | 157,393 | 96,804 (61.5%) | 78 | 17,246 | 2,067 | 47 | 34,231 | 855 | 6,143 |
| adsb-demod, weak bits 2 | 159,471 | 97,412 (61.1%) | 78 | 18,394 | 2,383 | 53 | 34,231 | 855 | 6,143 |
| adsb-sic | 158,201 | 97,004 (61.3%) | 78 | 17,508 | 2,076 | 47 | 34,534 | 861 | 6,171 |
| adsb-sic --erasures | 158,204 | 97,005 (61.3%) | 78 | 17,510 | 2,076 | 47 | 34,534 | 861 | 6,171 |
| readsb --no-fix | 138,837 | 86,066 (62.0%) | 75 | 13,539 | 1,308 | 32 | 31,819 | 816 | 5,257 |
| readsb default | 145,849 | 88,684 (60.8%) | 76 | 17,285 | 2,044 | 36 | 31,786 | 816 | 5,198 |

#### rx2

| Method | Frames | Confirmed by another receiver | Aircraft (confirmed) | Alone, CRC, known aircraft | Alone, CRC, new address ≥ 5 frames | Alone, CRC, new address < 5 frames | Alone, reply agrees | Alone, reply disagrees | Alone, no reference |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| adsb-demod, weak bits 0 | 127,046 | 96,302 (75.8%) | 85 | 12,846 | 4,927 | 13 | 10,912 | 324 | 1,722 |
| adsb-demod, weak bits 1 (default) | 131,281 | 98,183 (74.8%) | 85 | 14,613 | 5,518 | 10 | 10,911 | 324 | 1,722 |
| adsb-demod, weak bits 2 | 133,398 | 99,027 (74.2%) | 85 | 15,614 | 5,790 | 10 | 10,911 | 324 | 1,722 |
| adsb-sic | 131,947 | 98,405 (74.6%) | 85 | 14,858 | 5,566 | 10 | 11,052 | 325 | 1,731 |
| adsb-sic --erasures | 131,952 | 98,406 (74.6%) | 85 | 14,862 | 5,566 | 10 | 11,052 | 325 | 1,731 |
| readsb --no-fix | 112,810 | 85,068 (75.4%) | 79 | 11,687 | 4,522 | 3 | 9,893 | 295 | 1,342 |
| readsb default | 120,017 | 88,497 (73.7%) | 81 | 14,560 | 5,460 | 0 | 9,881 | 293 | 1,326 |

#### RTL-SDR

| Method | Frames | Confirmed by another receiver | Aircraft (confirmed) | Alone, CRC, known aircraft | Alone, CRC, new address ≥ 5 frames | Alone, CRC, new address < 5 frames | Alone, reply agrees | Alone, reply disagrees | Alone, no reference |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| adsb-demod, weak bits 0 | 35,547 | 32,871 (92.5%) | 57 | 915 | 0 | 8 | 1,673 | 5 | 75 |
| adsb-demod, weak bits 1 (default) | 36,952 | 34,149 (92.4%) | 57 | 1,042 | 0 | 8 | 1,673 | 5 | 75 |
| adsb-demod, weak bits 2 | 37,557 | 34,675 (92.3%) | 57 | 1,120 | 0 | 9 | 1,673 | 5 | 75 |
| adsb-sic | 36,966 | 34,157 (92.4%) | 57 | 1,045 | 0 | 9 | 1,675 | 5 | 75 |
| adsb-sic --erasures | 36,966 | 34,157 (92.4%) | 57 | 1,045 | 0 | 9 | 1,675 | 5 | 75 |
| readsb --no-fix | 33,348 | 30,934 (92.8%) | 52 | 880 | 0 | 0 | 1,460 | 2 | 72 |
| readsb default | 35,633 | 33,082 (92.8%) | 53 | 1,066 | 0 | 0 | 1,415 | 1 | 69 |

**Control.** Confirmed altitude replies of adsb-demod default, checked against the oracle with their own entries left out, disagree 1 of 67,195 (rx1), 2 of 67,002 (rx2) and 1 of 24,148 (RTL). A real reply rarely disagrees by chance, so *alone & disagrees* is close to a count of false address-parity decodes, and *alone & agrees* mostly real replies.

**Reading it.** *Alone* does not mean false: rx1 and rx2 have different antennas and hear different aircraft (rx2 alone decodes DF18 ADS-R rebroadcasts on 14 addresses that rx1 barely hears), and the RTL-SDR runs at low gain, so it confirms a small share of what the Pluto+ channels hear while almost everything it decodes is confirmed. A frame confirmed by another receiver can still be wrong only if both decoded the same wrong payload within 50 µs. On rx1, adsb-demod default decodes 9.2% more confirmed frames than readsb default (96,804 vs 88,684) with similar false indicators (855 vs 816 disagreeing alone replies; 47 vs 36 rare new addresses).

### Experimental Kalman position and repair studies

```sh
cmake -S core -B core/build/bench -DADSB_BUILD_BENCH=ON -DADSB_WERROR=ON
cmake --build core/build/bench --target adsb-position-prior-study adsb-kalman-repair-study adsb-demod
core/build/bench/bench/adsb-position-prior-study
core/build/bench/bench/adsb-position-prior-study --beast CLEAN_CLIP.beast --innovations
core/build/bench/bench/adsb-kalman-repair-study 911
core/build/bench/bench/adsb-kalman-repair-study 911 --candidates
core/build/bench/bench/adsb-kalman-repair-study 921 --degrade
```

The Beast study withholds observations to measure forecast and innovation
coverage. The IQ study reruns the actual bounded repair search and checks
exact transmitted bytes and timing. Use `adsb-demod --kalman-repair-nis-max N`
to compare an experimental cutoff on raw captures. Use a separate replay with
repairs disabled on the other receiver as the corroborating signal. See the
[Kalman handoff and capture comparisons](core/bench/POSITION_PRIOR.md).
The same notes give the commands to stream paired tar or ZIP captures and
single-channel IQ into the decoder. Use the controlled real-IQ replay to
attenuate, erase, or overlap known transmissions and score the original bytes
against the resulting repairs.

For PR #56 validation, replay the legacy and frozen fallback modes on
identical IQ and report exact companion matches, unresolved additions, and
baseline losses. Use the capture checksum in the handoff to identify the
December 9 selection, since two archives used the same basename. Keep
controlled impairment results separate from natural field estimates, and
reserve fresh recording sessions for evaluating default promotion.

### IQ capture clock accuracy

Mode S timing in the generator follows the four half-microsecond preamble
pulses and one-microsecond bit intervals in ICAO Annex 10. Adjacent active
half-bits merge, and the nominal pulse edges are the half-amplitude points
of the trapezoids. The simulator averages over each ADC sample aperture
using midpoint quadrature. [ICAO Annex 10, Volume IV, §3.1.2.2.5](https://applications.icao.int/tools/ATMiKIT/story_content/external_files/story_content/external_files/Annex10_Volume%204_cons.pdf#page=33)

`--ppm` sets the initial LO and ADC clock offset. Use
`--sample-clock-drift PPM/S` to change the ADC sample rate linearly over
physical time and `--lo-drift PPM/S` to exercise LO drift independently.
For starting offset `p` and drift `d`, the sample index at physical time
`t` is `Fs × t × (1 + (p + d × t / 2) × 10⁻⁶)`. For a nonzero sampling
drift, the renderer inverts this mapping at each sample aperture and the
SigMF annotations store both the arrival time and sample coordinate.
`core:sample_rate` gives the nominal rate the decoder sees. [MathWorks sample-rate offset model](https://www.mathworks.com/help/comm/ref/comm.samplerateoffset-system-object.html)

From the repository root after a release build:

```sh
mkdir -p core/build/clock-fidelity
base=core/build/clock-fidelity/positive
core/build/release/tools/adsb-iqsynth -o "$base" \
  --seed 429 --aircraft 150 --duration 6 --rate 2400000 --format cu8 --tail 1 \
  --ppm 20 --sample-clock-drift 25 --noise-figure 14 \
  --ground-reflection 0.7 --reflector 40.06,-88.25,250,6
core/build/release/tools/adsb-demod "$base.sigmf-meta" --beast "$base.cpp.beast"
python3 core/scripts/iq-score.py "$base.sigmf-meta" "$base.cpp.beast" \
  --df 17 --clock-metrics --json
```

Repeat with `--sample-clock-drift -25` and `0` for the negative and steady
controls. The ±25 ppm/s settings intentionally stress timing. For the
MATLAB-language comparison, use the full receiver from the [receiver
analysis](bench/matlab/RECEIVER_ANALYSIS.md#improved-receiver-profiles) and
score its Beast output with the same command.

`--clock-metrics` requires Mode S Beast timestamps counted from sample zero
at the nominal sample rate. It applies the usual four-sample match window
without fitting away a decoder delay. Nominal errors compare the exported
timestamp directly to physical truth. Calibrated errors apply the known
simulation clock mapping to that timestamp first. Adjacent gap errors use
only pairs that were consecutive in arrival truth and in the decoded
stream. The report also counts backward emitted timestamps and any matched
reply that arrived more than one Beast tick before a previously emitted
match. Report loss and unmatched output alongside timing percentiles,
which describe matched replies only. Each Beast tick is 83.33 ns.

On the seed 429 captures, the full MATLAB-language receiver compared the
decoded payload waveform at the selected timestamp and its two neighbouring
Beast ticks. This reduced the calibrated timestamp tail while keeping the
same DF17 matches and emitted order. The MATLAB-language runs used Octave
9.4.

| ADC drift | Decoder | DF17 matched of 3,537 | Nominal timestamp p99 | Calibrated timestamp p99 | Calibrated adjacent gap p99 |
|---|---|---:|---:|---:|---:|
| +25 ppm/s | C++ | 1,626 | 556.79 µs | 81.46 ns | 140.16 ns |
| +25 ppm/s | MATLAB-language receiver | 1,706 | 556.79 µs | 81.46 ns | 140.65 ns |
| −25 ppm/s | C++ | 1,623 | 322.21 µs | 76.98 ns | 124.43 ns |
| −25 ppm/s | MATLAB-language receiver | 1,692 | 323.41 µs | 76.98 ns | 124.43 ns |

Before the waveform fit, the MATLAB-language receiver's calibrated p99 was
103.69 ns and 101.86 ns respectively. None of these runs produced backward
timestamps or reordered matches. The negative-drift MATLAB-language run had
one unmatched late copy. The default IQ and metadata regression hashes
still pass, and the drifting fixture produced identical IQ and metadata
with one and two rendering threads.

The same timestamp fit kept all 7,873 prior matches on the 600-aircraft
seed 424 capture, with zero unmatched outputs or reorders. At zero sample
clock error it gave p99 and p99.9 absolute timestamp errors of 44.62 ns and
78.58 ns, with an adjacent-gap p99 of 76.71 ns from 5,004 adjacent pairs.

In a separate 2-second floating-point convergence run (seed 430, 75
aircraft, +25 ppm/s), raising the midpoint count from 8 to 32 reduced RMS
sample error relative to 64 points from 0.01419 to 0.00071 of full scale.
These errors are per I or Q component across the recording. C++ matched
289 of 567 DF17 replies at all four resolutions (8, 16, 32 and 64), with
calibrated p99 timestamp error of 53.96 ns. Use an oversampling sweep when
changing pulse, clock or channel settings for a timing benchmark.

For HFT feed benchmarks, keep capture event time, replay release time and
receiver processing time separate. The clock experiment measures event-time
accuracy under a known ADC model. For NIC and host latency, use the
release-lag and transport measurements in the [lab harness](bench/lab/README.md)
for those stages. Nasdaq ITCH timestamps are
nanoseconds since midnight, and MoldUDP64 separately provides sequence
numbers. Validate order-book and exchange-specific workloads against those
fields and representative market captures. [RFC 7679 on wire and host time](https://www.rfc-editor.org/rfc/rfc7679.html#section-3.7) · [Nasdaq TotalView-ITCH 5.0](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification_5.0.pdf#page=2) · [MoldUDP64](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/moldudp64.pdf#page=3)

### Transponder carrier frequency (study method)

```bash
cd core
scripts/check-carrier.sh build/release
```

17 checks on generator scenarios with known offsets, drifts, Doppler and receiver error, including a one-sided tail of high transponders, a receiver drift that changes which aircraft form the main group, and the aircraft-database grouping; plus unit tests (`core/scripts/test_carrier_study.py`). **CI:** step *Carrier frequency* in job `iq`.

| Result (60 aircraft, 60 s, 2.4 MS/s, receiver +12 ppm known) | Source | Where measured |
|---|---|---|
| Per message: error p50 23 Hz, p95 117 Hz; Doppler error p50 0.4 Hz; per aircraft: offset error p50 6 Hz, drift error p50 0.08 Hz/s | core/README.md *Transponder frequency study* | Synthetic, machine-independent |
| The study itself (offsets and drifts by aircraft type and operator) | core/README.md *Real capture*, *Who is in the tail* | The professor's capture (2026-11-30), not in the repository |

On a real recording (core/README.md; keep the gain below clipping). 10 minutes at 2.4 MS/s is about 2.9 GB:

```bash
rtl_sdr -f 1090000000 -s 2400000 -g 30 -n 1440000000 capture.cu8
core/build/release/tools/adsb-carrier capture.cu8 --format cu8 --rate 2.4e6 --receiver LAT,LON,ALT_M --out messages.csv
python3 core/scripts/carrier-study.py messages.csv --rx-drift 10 --types data/aircraft-types-by-hex.json --aircraft-out aircraft.csv
```

#### ATSC receiver calibration

The [December 2 discussion notes](README_UPDATES.md#227-ideas-from-the-discussion-of-2026-12-02) report that Prof. Lariviere measured the pilot tones of eight Chicago ATSC stations from Willis Tower and the Hancock Center on his Pluto+ RX2 input. The median was **−0.084 ppm**. The station estimates differed by up to 1.2 ppm, and the median varied by about 0.005 ppm between runs. The latter is repeatability. Absolute accuracy depends on the stations' frequency references and the measurement setup.

To estimate receiver error with this approach, compare the receiver's indicated pilot RF frequency with the expected pilot frequency for each station. An unshifted ATSC 1.0 8-VSB pilot is nominally 309,440.559 Hz above the lower edge of its physical RF channel. Use the precise frequency and account for any known station-specific offset. [ATSC A/54A, §8.5](https://www.atsc.org/wp-content/uploads/2015/03/a_54a_with_corr_1.pdf#page=76)

For a receiver whose tuning and sample clocks share one reference, the implied clock error in ppm is `1e6 × (expected RF / indicated RF − 1)`. A reference running fast makes the receiver indicate a lower frequency, so the estimate is positive. Take the median across stations. The discussion notes provide the aggregate result. Recalculating it requires the station list, the expected and measured pilot frequencies, and the measurement settings.

The [initial analysis](core/README.md#transponder-frequency-study-readme_updatesmd-225) used **−0.079 ppm**, the midpoint of the reported −0.078 to −0.080 ppm from one Willis Tower pilot near 530 MHz. The later study by type, year built and operator used the reported eight-station median for the same ADS-B recording. At 1090 MHz, `--rx-ppm -0.084` contributes about −91.6 Hz to the corrected carrier offset at band center, a shift of about −5.5 Hz from the earlier correction. Pass the signed value directly. For another recording, use the calibration for its receiver and clock setup.

The commands below reproduce the study by type, year built and operator. `data/aircraft-db/SOURCE.txt` records the downloaded database. The default URL follows tar1090-db's moving `csv` branch. The results used commit `f8ae9ac` (2026-11-30, SHA-256 `71874aceee874e3bcd263a44ae794263fcd3685997c764f5b551240f1f46679f`), which the pinned URL below fetches.

```bash
AIRCRAFT_DB_URL=https://raw.githubusercontent.com/wiedehopf/tar1090-db/f8ae9ac90d6e1a83c550bf695e4bea231f706a87/aircraft.csv.gz \
  core/scripts/fetch-aircraft-db.sh
grep sha256 data/aircraft-db/SOURCE.txt   # 71874ace…679f
core/build/release/tools/adsb-carrier rx2_20261130_192146.sc16 --format sc16q11 --rate 2.4e6 --center 1090e6 \
  --receiver 41.8825,-87.6441,180 --out messages.csv
python3 core/scripts/carrier-study.py messages.csv --rx-ppm -0.084 --min-messages 100 \
  --aircraft-db data/aircraft-db/aircraft.csv.gz --aircraft-out aircraft.csv
```

---

## Microbenchmarks

```bash
cd core
cmake --preset bench && cmake --build --preset bench -j
./build/bench/bench/adsb_bench
taskset -c 2,3 ./build/bench/bench/adsb_bench          # Linux, pinned
```

Covers the SPSC ring, histogram, CRC/decoder/CPR, track store and engine, shm ring, demodulator stages and magnitudes, and the arbiter (`core/bench/`). **CI:** job `bench-build` runs `adsb_bench --benchmark_min_time=0.01s` only to check the benchmarks run.

| Result | Source | Where measured |
|---|---|---|
| CRC-24 syndrome 8 ns; decode one DF17 22 ns; CPR global 19–30 ns; track lookup at 4,000 aircraft 2.4 ns (flat) vs 8.1 ns (`unordered_map`); full engine per frame, 300 aircraft, 118 ns vs 124 ns naive | core/README.md *Indicative numbers* | Laptop. **Benchmark host** (lab `core` step writes `microbench.json`) |

---

## Benchmark-host suite

`bench/lab/run.sh` runs the benchmarks above on a Linux host in one command (bench/lab/README.md). Get the code there with `git clone` / `git pull` only.

```bash
sudo apt-get install -y build-essential cmake ninja-build pkg-config liburing-dev python3 ethtool iputils-ping
bench/lab/run.sh --dry-run --steps all --tx-port PORT_A --rx-port PORT_B     # shows what would run; changes nothing
bench/lab/run.sh --cpus 2,3                                                  # host build test core demod transports
bench/lab/run.sh --cpus 2,3 --steps xdp --tx-port PORT_A --rx-port PORT_B     # two unused NIC ports cabled together; sudo
bench/lab/run.sh --steps legacy                                              # before/after benchmark (Docker, ~25 min)
bench/lab/run.sh --cpus 2,3 --steps iqlatency --iq rx2_20261130_192146.sc16 --iq-format sc16q11   # IQ sample-to-wire (~32 min)
```

| Step | Runs |
|---|---|
| `host` | `check-host.sh --json`, CPU, kernel, NICs |
| `build` | `release` (with tests), `bench`, `naive-baseline`, all with `-DADSB_WERROR=ON` |
| `test` | `ctest --preset release`, `check-determinism.sh`, `gen.py --check` |
| `core` | `adsb_bench` (JSON), `adsb-synth` 3,000 aircraft × 120 s, replay at max speed and `--pipeline --speed 20 --busy-wait` for the optimized and naive builds, `check-overload.sh`, `adsb-shm-bench` at 10k / 100k / 1M msg/s |
| `transports` | `adsb-tx-bench --transport all` (kernel, io_uring with and without SQPOLL) |
| `xdp` | AF_XDP send and receive, copy then zero-copy, then 10× the rate in the best mode |
| `legacy` | `bench/legacy/run.sh` |
| `iqlatency` | `core/scripts/iq-latency.py` on `--iq FILE`: 120 s at real time × blocks 4,096 / 16,384 / 65,536 × 5 rounds, published with `--batch-us 0` to `adsb-feed-cli` |

Options: `--quick` (every step short, to check the suite works), `--tune 2-5` (applies `core/scripts/tune-host.sh` for the run and reverts it; ask first on a shared machine), `--out DIR`, `--rate`, `--size`, `--rounds`. Results: `bench/lab/runs/<UTC time>/` (`SUMMARY.md`, one log per step, `host.json`, `microbench.json`, `legacy/`) and a `.tar.gz` of it to copy back; `python3 bench/lab/analyze.py RUN.tar.gz` prints the tables for REPORT.md's benchmark-host TODOs. Check `release lag` in `core.log` before trusting any tail: a p99 far above a few µs means the host stalled the threads.

Host tuning by hand: `core/scripts/tune-host.sh --dry-run --cpus 2-5` (`--apply` needs root, `--revert` undoes it, `--status` shows the state).

**Not in the suite yet** (run by hand on the host, with the commands above): demodulator speed (`adsb-demod` on a generator file), feed latency over kernel UDP (`adsb-feed-cli`) and shared memory end to end (`adsb-shm-cli`), gateway latency (`check-gateway.sh`, `adsb-ws-client.mjs`), the arbiter's cost.

---

## What needs hardware

The [current analytics plan](README_UPDATES.md#current-analytics-plan) starts with saved or simulated input. The setups below are needed for specific live, calibration and engineering experiments.

| Access or equipment | Experiment |
|---|---|
| Paired complex IQ and antenna spacing, orientation, timing and reference metadata | Coherent RX array calibration and angle of arrival. Existing matched capture pairs support offline frame union and noncoherent diversity. |
| Longer calibrated IQ sessions with a documented frequency reference | Transmitter stability and classification across aircraft, operators and sessions |
| Matched skyline media and source timestamp metadata | Verify camera pose, clocks, aircraft associations and the demonstration overlay |
| Supervisor's Pluto+ with verified live output and capture settings | Optional live acquisition timing on the capture receiver |
| Physical RTL-SDR and 1090 MHz antenna | Live `librtlsdr` verification and the USB transfer-size sweep on the separate lab input |
| Linux benchmark host, supporting NIC or two hosts as required | Historical transport tails, AF_XDP zero-copy, isolation and optional live hardware timestamp experiments |
| Alveo U55C VM with a compatible runtime and model | Optional aircraft detector acceleration after establishing a labeled baseline |

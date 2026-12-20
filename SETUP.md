# Team Setup Guide

Build and test the Group 09 ADS-B analytics tools on your machine. The normal offline path uses a C++ build and Python scoring with recorded or generated IQ. MATLAB and live receiver hardware are optional for the corresponding experiments.

- [Current analytics plan](README_UPDATES.md#current-analytics-plan) and [professor feedback tracker](PROFESSOR_FEEDBACK.md)
- [Synthetic IQ and real capture procedures](REPRODUCING.md#synthetic-iq-demodulator-iq-live-ab-arbitration-carrier-frequency)
- [IQ Workbench user guide](bench/iq-gui/USER_GUIDE.md) for a tools-only build, a first browser experiment and optional dashboard replay
- [MATLAB setup and comparisons](bench/matlab/README.md) and the [Group 09 dashboard](bench/group05/README.md#launch)

**Before you change anything, read [TEAM.md](TEAM.md):** who owns which role, what is left, and how changes reach `main` (a branch and a pull request that all three other teammates review; a reviewer merges, never the author).

---

## 1. What exists today

Implemented, tested, and running in CI (details in [core/README.md](core/README.md)):

| Piece | Location |
|---|---|
| CMake project, presets, CI | `core/CMakeLists.txt`, `core/CMakePresets.json`, `.github/workflows/core.yml` |
| Lock-free SPSC ring, latency histogram, clocks | `core/include/adsb/common/` |
| CRC-24, Mode S / ADS-B decoder **and encoders**, CPR | `core/include/adsb/modes/` |
| Beast protocol parser | `core/include/adsb/ingest/beast.hpp` |
| `.adsbrec` recording format | `core/include/adsb/record/` |
| Synthetic traffic and 1090 MHz IQ with truth | `core/include/adsb/sim/`, tools `adsb-synth` and `adsb-iqsynth` |
| Offline IQ demodulation and frame scoring | `adsb-demod`, `core/scripts/iq-score.py`, `core/scripts/compare-iq.py` |
| Track state engine + flat track table | `core/include/adsb/state/` |
| Live Beast ingest from readsb (`adsb-live`), with reconnect and recording | `core/include/adsb/ingest/beast_tcp.hpp`, tool `adsb-live`, test `bench/live/` |
| Replay (inline / two-thread pipeline), determinism check | `core/include/adsb/replay/`, tool `adsb-replay`, `core/scripts/check-determinism.sh` |
| Naive baseline build (mutex queues, `unordered_map`) | preset `naive-baseline` |
| Feed wire spec v1 + C++/JS/Python code generator | `protocol/` |
| TLA+ model of gap recovery, checked with TLC | `spec/` |
| Feed publisher, retransmit and snapshot servers, subscriber library (Workstream E, kernel UDP) | `core/include/adsb/feed/`, tools `adsb-publish`, `adsb-feed-cli`, `core/scripts/check-feed.sh` |
| WebSocket gateway (Node) for the dashboard | `gateway/`, `gateway/scripts/check-gateway.sh` |
| Host capability check / host tuning | `core/scripts/check-host.sh`, `core/scripts/tune-host.sh` |

See [TEAM.md](TEAM.md) for current assignments and the [feed specification](protocol/feed_spec.md) for the wire format.

---

## 2. Install prerequisites

Install a **C++20 compiler**, **Git** and **CMake 3.25+** for the
[version 6 presets](core/CMakePresets.json) used below. The dashboard and
direct builds with `cmake -S core` work with CMake 3.24. Ninja is optional.
The first test or benchmark configuration downloads the corresponding
GoogleTest or Google Benchmark dependency.

The [IQ Workbench](bench/iq-gui/README.md) uses Python 3.9+ and the C++ tools. Base MATLAB is optional for [waveform generation](bench/matlab/WAVEFORM_GENERATOR.md). The stock [MathWorks receiver comparison](bench/matlab/README.md#first-comparison) also uses Communications Toolbox and example helpers. The regular C++ build and tests run independently.

### Receiver data

For authorized course recordings, see the [on-demand Box workflow](data/BOX_IQ_PULL.md).
The automated checks use generated fixtures and need no Box account or radio.

The project uses the **HamGeek ADI Pluto+ 70 MHz–6 GHz SDR** as its ADS-B
capture receiver. The listed configuration has an AD936x RF transceiver
and an XC7Z020 FPGA. [AliExpress item `3256808887083049`](https://www.aliexpress.us/item/3256808887083049.html)

The supervisor's saved ADS-B capture is interleaved SC16Q11 IQ at 2.4 MS/s.
Run it through the live pipeline from the repository root after building the
Release tools. The file is supplied separately from the repository.

```bash
core/build/release/tools/adsb-live --iq /path/to/rx2_20261130_192146.sc16 \
  --iq-format sc16q11 --iq-rate 2400000
```

Use `--publish 127.0.0.1:41900` to send tracks to a local gateway. If an
external receiver service exposes Beast TCP, `adsb-live` accepts its host
and port with `--host HOST --port PORT`. Direct `librtlsdr` input is a
separate lab configuration for an RTL-SDR dongle. [Capture provenance](REPRODUCING.md#november-30-real-iq-results)

For the paired demo, keep the original complex IQ from each channel and its
receiver ID, antenna coordinates and orientation, gain, clock and frequency
reference. Save channel-specific timestamps and a matching skyline interval.
These inputs support the beamforming comparison, site ray trace and
receiver-level RF measurements. [Demo inputs](REPRODUCING.md#rf-evidence-for-the-skyline-demo)

### macOS

```bash
xcode-select --install
```

```bash
brew install cmake ninja
```

Apple clang 15+ works for everything except libFuzzer (use the `fuzz-standalone` preset instead; see §5).

### Ubuntu 24.04 / Debian 12 / Raspberry Pi OS (Bookworm)

```bash
sudo apt-get update && sudo apt-get install -y build-essential cmake ninja-build git clang liburing-dev pkg-config
```

**Ubuntu 22.04** ships CMake 3.22, which is too old. Install a newer one with `pip install --user cmake` (or from Kitware's apt repository), then check `cmake --version`.

### Windows

Use WSL2 with Ubuntu 24.04 and follow the Ubuntu steps. Native MSVC is not supported, because the code uses GCC/Clang builtins and POSIX clocks.

---

## 3. Clone, build, and run the tests

```bash
git clone https://github.com/ryan-air/IE421-G19-ADSB.git adsb
cd adsb/core
```

```bash
cmake --preset debug && cmake --build --preset debug -j && ctest --preset debug
```

Check that CTest reports `100% tests passed, 0 tests failed`. The number of tests depends on the platform and build options.

The first configure takes a minute because it downloads the test frameworks. Later builds are incremental. Add `-G Ninja` after `--preset debug` on the first configure if you installed Ninja.

### Analytics checks

Run these commands from the repository root with Node 22 and Python 3.11–3.13
on macOS or Linux. Use an activated virtual environment for NumPy and SciPy.
The [analytics workflow](.github/workflows/analytics.yml) runs these checks
on relevant pull requests and pushes to `main`.

```bash
python3 -m pip install numpy==2.2.4 scipy==1.15.2
export ADSB_BUILD=core/build/analytics
cmake -S core -B "$ADSB_BUILD" -DADSB_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build "$ADSB_BUILD" --parallel 4 --target adsb-iqsynth adsb-demod \
  adsb-beast-import adsb-replay adsb-decode adsb-carrier adsb-publish adsb-synth
node --test --test-timeout 120000 bench/group05/*.test.mjs
python3 -m unittest discover -s bench/iq-gui -v
python3 -m unittest discover -s bench/coherent -v
python3 -m unittest discover -s core/bench -p test_forecast_studies.py -v
python3 -m unittest discover -s core/bench -p test_recovery_comparison.py -v
python3 -m unittest discover -s core/scripts -p test_box_rx_pull.py -v
unset ADSB_BUILD
```

Without `ADSB_BUILD`, Python skips tests that call compiled tools.
The dashboard tests exercise track conversion, panels and replay on localhost.
For the browser walkthrough, see the [dashboard guide](bench/group05/README.md).
**MATLAB is optional locally.** All commands above run without MATLAB or
a MathWorks license. GitHub Actions installs MATLAB on its own runner for
the separate [MATLAB suite](bench/matlab/README.md#automated-tests) and checks
C++ recovery on two MATLAB-generated recordings. You can also
[import a shared SigMF pair](bench/iq-gui/USER_GUIDE.md#import-a-recording)
on the standard offline setup.
You only need a local installation to run that suite or the MATLAB experiments yourself.

---

## 4. Before you push: sanitizers

Run the preset commands below from `core/`.

CI runs every change with GCC and Clang under AddressSanitizer, UndefinedBehaviorSanitizer, and ThreadSanitizer, with warnings treated as errors. Run the same locally first so CI stays green:

```bash
cmake --preset asan && cmake --build --preset asan -j && ctest --preset asan
```

```bash
cmake --preset tsan && cmake --build --preset tsan -j && ctest --preset tsan
```

To build with warnings as errors, the way CI does, add `-DADSB_WERROR=ON` to the configure step, for example `cmake --preset release -DADSB_WERROR=ON`.

### All presets

| Preset | Use it for |
|---|---|
| `debug` | Day-to-day development |
| `asan` | Memory errors and undefined behavior |
| `tsan` | Data races. **Required** for anything touching threads or atomics |
| `release` | Optimized build + tests + tools |
| `naive-baseline` | Same code with mutex queues and `std::unordered_map`, for before/after comparisons |
| `bench` | Microbenchmarks (`-O3`, native CPU, LTO) |
| `fuzz` | libFuzzer (Linux, LLVM clang) |
| `fuzz-standalone` | Fuzz targets with a portable driver (macOS, any compiler) |

Each preset builds into its own folder under `core/build/<preset>/`, so they never interfere with each other.

---

## 5. Synthetic traffic, replay, and the determinism check

No receiver is needed to work on the pipeline: generate traffic, then replay it.

```bash
cmake --preset release && cmake --build --preset release -j
```

```bash
./build/release/tools/adsb-synth -o /tmp/traffic.adsbrec --aircraft 200 --duration 120 --lines 2
```

```bash
./build/release/tools/adsb-replay /tmp/traffic.adsbrec
```

```bash
./build/release/tools/adsb-replay /tmp/traffic.adsbrec --pipeline --speed 20
```

The first replay prints counters (tracks, positions, duplicates, rejected frames) and a SHA-256 of everything the track engine emitted. The second runs the two-thread pipeline at 20× real time and prints latency percentiles. The same seed always produces the same recording, and the same recording always produces the same hash, at any speed and with or without `--pipeline`. If you change the engine and the hash changes, the output changed.

Before/after comparison and the full determinism check (CI runs this):

```bash
cmake --preset naive-baseline && cmake --build --preset naive-baseline -j
```

```bash
./scripts/check-determinism.sh build/release build/naive-baseline
```

### With a real receiver (readsb running)

`adsb-live` connects to readsb's Beast output port, tracks aircraft, and can record everything for replay later. It reconnects by itself if readsb restarts.

```bash
./build/release/tools/adsb-live --host PI_ADDRESS --port 30005 --record /tmp/live.adsbrec --receiver 40.0392,-88.2781
```

`bench/live/run.sh` tests this end to end in Docker against a real readsb, including a readsb restart (CI runs it too).

### With a saved IQ recording

Use the release build, Python 3, and readsb v3.16.21 to compare both
demodulators on a saved 2.4 MS/s IQ capture. Follow the
[IQ comparison instructions](REPRODUCING.md#real-iq-demodulator-comparison).

### The feed: publisher and subscribers

`adsb-publish` replays a recording through the pipeline and publishes the tracks as the sequenced UDP feed (multicast `239.19.0.1:41900` by default), with the retransmit server (UDP 41901) and snapshot server (TCP 41902) alongside. `adsb-feed-cli` subscribes, recovers any gaps, and prints what it reconstructed. Start one or more subscribers, then the publisher:

```bash
./build/release/tools/adsb-feed-cli --interface 127.0.0.1 --until-end
./build/release/tools/adsb-publish /tmp/traffic.adsbrec --interface 127.0.0.1 --speed 10
```

Both print a `book digest` line at the end, and they must be identical. To publish a live receiver instead of a recording, add `--publish 239.19.0.1:41900 --publish-interface ADDR` to `adsb-live`. Useful options: `--drop-rate 0.01 --drop-burst 3` (on either side) injects loss, `--ring 2048` shrinks the retransmit window so subscribers fall back to snapshots, and `--batch-us 50` batches messages per datagram. Use `--interface 127.0.0.1` on one machine. Across machines, use the wired interface's address, since Wi-Fi drops multicast. `scripts/check-feed.sh build/release` runs the full loss, late-join and restart test (CI runs it too).

### The Group 09 dashboard and gateway

Follow the [dashboard launch guide](bench/group05/README.md#launch)
for live or recorded traffic. The dashboard opens at
[127.0.0.1:8001](http://127.0.0.1:8001/). The gateway supplies WebSocket
tracks and [diagnostics](http://127.0.0.1:8080/gateway/stats) on port 8080.
See the [gateway guide](gateway/README.md#tests) for protocol and integration tests.

To use a separate synthetic replay feed and the optional IQ Workbench
panel, follow the [dashboard walkthrough](bench/iq-gui/USER_GUIDE.md#open-the-workbench-in-the-dashboard).

### Fall 2025 baseline (the "before" numbers)

`bench/legacy/` runs the unmodified Fall 2025 pipeline (streamer, Postgres, Node API) in Docker, feeds it synthetic traffic through readsb in real time, and measures latency, data loss, and map accuracy against ground truth. Findings so far: [bench/results/legacy-baseline/](bench/results/legacy-baseline/README.md).

```bash
RESULTS_DIR="$PWD/build/legacy-check" bench/legacy/run.sh
```

It takes about 25 minutes and needs about 2 GB of free disk. On the benchmark host, `bench/lab/run.sh --steps legacy` runs this benchmark and collects the results in one directory ([bench/lab/README.md](bench/lab/README.md)).

---

## 6. Feed protocol and TLA+ model

The feed's wire format is defined once in `protocol/schema/feed_v1.json`. After editing it, regenerate the C++, JavaScript, and Python code and run the cross-language tests, from the repository root:

```bash
python3 protocol/gen.py
```

```bash
python3 -m unittest discover -s protocol/tests && node protocol/tests/test_feed.mjs
```

The gap-recovery protocol is model-checked with TLA+ (needs Java 11+; the script downloads a pinned `tla2tools.jar`):

```bash
bash spec/run-tlc.sh
```

---

## 7. Fuzzing

**macOS (or any compiler):**

```bash
cmake --preset fuzz-standalone && cmake --build --preset fuzz-standalone -j
```

```bash
./build/fuzz-standalone/fuzz/fuzz_decoder -runs=1000000 -max_len=15 fuzz/corpus/decoder
```

```bash
./build/fuzz-standalone/fuzz/fuzz_beast -runs=300000 fuzz/corpus/beast
```

**Linux with LLVM clang (real coverage-guided fuzzing):**

```bash
cmake --preset fuzz && cmake --build --preset fuzz -j
```

```bash
./build/fuzz/fuzz/fuzz_decoder -max_total_time=300 fuzz/corpus/decoder
```

If a fuzzer finds a crash, it writes a `crash-*` file into the current directory. Add that input as a unit test when you fix the bug.

---

## 8. Benchmarks

```bash
cmake --preset bench && cmake --build --preset bench -j
```

```bash
./build/bench/bench/adsb_bench
```

These are supporting infrastructure benchmarks. Use a quiet Linux benchmark host with isolated cores for production timing comparisons. The `tune-host.sh` dry run shows the pending configuration. Applying it requires root and `--revert` restores the prior configuration.

```bash
./scripts/tune-host.sh --dry-run --cpus 2-5
```

then pin the run, for example `taskset -c 2,3 ./build/bench/bench/adsb_bench` or `adsb-replay ... --cpus 2,3`.

---

## 9. Check hardware capabilities

Use the host inventory for optional live-receiver, camera-node and transport benchmark setups.

```bash
./scripts/check-host.sh
```

```bash
./scripts/check-host.sh --json > host-$(hostname).json
```

Include host capabilities with the experiment record. Transport and live-ingest experiments can use these setups.
- a Linux machine with **≥ 8 physical cores**, **Intel RDT (`cat_l3`)**, and root access (benchmark host);
- NICs reporting **`hw_timestamps=yes`** and **`af_xdp_zero_copy_driver=yes`** (wire-latency and kernel-bypass experiments);
- a Raspberry Pi 5 with an RTL-SDR (`rtl_sdr` row).

---

## 10. Testing on Linux from a Mac (Docker)

Some things (GCC builds, libFuzzer, the Linux checks in `check-host.sh`) only run on Linux. With Docker Desktop running, from the repository root:

```bash
docker run --rm -it -v "$PWD":/src:ro ubuntu:24.04 bash -c "apt-get update -qq && apt-get install -y -qq cmake ninja-build g++ ca-certificates >/dev/null && cmake -S /src/core -B /tmp/build -G Ninja -DCMAKE_BUILD_TYPE=Debug -DADSB_BUILD_TESTS=ON -DADSB_WERROR=ON && cmake --build /tmp/build && ctest --test-dir /tmp/build"
```

The source is mounted read-only and the build goes to `/tmp` inside the container, so it never touches your macOS build folders. A container is fine for correctness but not for latency measurements.

---

## 11. Working on the code

- **Branch per change** (`git checkout -b feature/track-state`), open a pull request, and let CI pass before merging.
- **New code goes in `core/`:** public headers in `include/adsb/<area>/`, sources in `src/<area>/`, tests in `tests/test_<name>.cpp`. Add new sources to the `adsb_core` target in `core/CMakeLists.txt` and new test files to `core/tests/CMakeLists.txt`.
- **Hot-path rules** (README_UPDATES.md §4): no allocation after startup, no locks, no exceptions, fixed-size POD messages, event time instead of wall time.
- **Every decoder change needs a test vector.** Published examples are best, otherwise synthetic frames with a corrected CRC (see `fix_parity` in `tests/test_decoder.cpp`).
- **Anything with threads or atomics must pass `tsan`.**
- **Track engine changes:** run `scripts/check-determinism.sh` and the `EndToEnd` tests, which compare engine output against the synthetic generator's ground truth.
- **Feed format changes:** edit `protocol/schema/feed_v1.json`, never the generated files, then run `python3 protocol/gen.py`.

---

## 12. Troubleshooting

| Problem | Fix |
|---|---|
| `CMake 3.24 or higher is required` | Install a newer CMake (see §2) |
| Configure hangs or fails downloading GoogleTest | First configure needs internet; retry on a network that allows GitHub |
| `ThreadSanitizer: unexpected memory mapping` (or the ASan equivalent) on Linux | Kernel ASLR entropy too high for the sanitizer runtime: `sudo sysctl -w vm.mmap_rnd_bits=28` |
| `library 'libclang_rt.fuzzer_osx.a' not found` on macOS | Apple clang has no libFuzzer; use the `fuzz-standalone` preset |
| A preset fails after switching compilers | Delete that preset's folder (`rm -rf core/build/<preset>`) and configure again |
| `check-host.sh` says "Not Linux" | Expected on macOS: the Mac is for development, not latency numbers |

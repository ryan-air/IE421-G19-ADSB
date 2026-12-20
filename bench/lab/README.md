# Benchmark host suite

`bench/lab/run.sh` bundles Linux host, replay and transport engineering benchmarks in one directory and a `.tar.gz` archive. Use a quiet host for repeatable timing tails. The [Group 09 analytics experiments](../../REPRODUCING.md#synthetic-iq-demodulator-iq-live-ab-arbitration-carrier-frequency) have separate synthetic-truth and paired-capture procedures.

| Step | What it measures | Needs |
|---|---|---|
| `host` | CPU, kernel, NICs (driver, queues, timestamping), `check-host.sh --json` | nothing |
| `build` | release (with tests), bench (native + LTO), naive-baseline builds | compiler, CMake |
| `test` | unit tests, determinism check, `gen.py --check` (the numbers are only worth something if these pass) | build |
| `core` | Microbenchmarks, maximum-speed replay at 3,000 and 10,000 aircraft, paced replay at 20× and 5× respectively, overload checks, saturation sweep (0.25–4 M frames/s) and shared-memory ring (10 k / 100 k / 1 M msg/s) | build |
| `demod` | demodulator speed on a synthetic 150-aircraft, 40 s, 2.4 MS/s file, 5 rounds: ns/sample, and cycles/sample from `perf stat` | build; `perf` for counted cycles |
| `transports` | feed UDP transports over loopback: kernel `sendto()`, io_uring with and without SQPOLL | build (io_uring needs `liburing-dev`) |
| `xdp` | AF_XDP send and receive over a real NIC, copy and zero-copy mode, against kernel UDP in the same rounds | build, two unused NIC ports cabled to each other and sudo |
| `legacy` | [Fall 2025 comparison](../legacy/README.md) with database, API and WebSocket probes and estimated browser update delays | Docker with the Compose plugin, about 3 GB of disk |
| `carrier` | Message carrier frequency, per-aircraft offset, drift and Allan deviation from recorded IQ | build, `--receiver`, and either `--iq FILE` or an RTL-SDR with `rtl_sdr` |
| `iqlatency` | Time from the last replayed IQ sample to sending a feed datagram, by replay block size, plus subscriber latency | build and `--iq FILE` with 120 s of data (10 s for `--quick`) |

The default steps are `host build test core demod transports`, plus `xdp` when
ports are given. An explicit `--steps` list replaces these defaults. Include
`build` on a fresh checkout, e.g. `--steps build,test,core`. A failed build
skips dependent steps. Other failures can truncate a step while the remaining
steps still run, so check `SUMMARY.md` and each step log.

See the [dual Xeon benchmark report](../results/2026-12-20-xeon.md) for a worked example with [both UDP sweep directions](../results/2026-12-20-xeon-sweeps.csv) and [commands to repeat the sweeps](../results/2026-12-20-xeon.md#repeating-the-sweeps).

## Runbook for the lab machine

This runbook assumes a Git checkout on the lab machine. Each run produces one `.tar.gz` archive.

### 1. Prerequisites

- **Build environment.** Use Linux, CMake 3.25+ for the [version 6 presets](../../core/CMakePresets.json), and GCC 12+ or Clang 15+. The runner accepts `CXX` to select a specific compiler. AF_XDP and io_uring also require kernel support.
- **Packages** (Ubuntu/Debian):

  ```bash
  sudo apt-get install -y build-essential g++-12 cmake pkg-config git python3 liburing-dev ethtool iproute2 iputils-ping
  sudo apt-get install -y linux-tools-common linux-tools-$(uname -r)   # perf: counted cycles in the demod step
  sudo apt-get install -y docker.io docker-compose-v2                   # only for the legacy step (or Docker's own docker-ce + compose plugin)
  sudo apt-get install -y rtl-sdr                                      # carrier step with a dongle
  sudo apt-get install -y librtlsdr-dev                                # live adsb-live --iq rtlsdr:0 outside the suite
  ```

  Without `liburing-dev` the io_uring rows stay empty (everything else runs). The first build downloads googletest and Google Benchmark from github.com. Check `cmake --version` before building. The preflight check accepts 3.24, but the presets require at least 3.25.
- **Cycle estimates.** When `perf stat` can count cycles and task time, the analyzer uses the measured clock rate. Otherwise it uses the CPU's reported maximum clock if available. Check the source next to cycles/sample before citing a result.
- **AF_XDP zero-copy (xdp step):** two free ports, cabled port to port, on a NIC whose driver supports zero-copy: Intel `ice` (E810), `i40e` (X710/XL710), `ixgbe` (82599/X5x0), `igc` (I225/I226), Mellanox `mlx5` (ConnectX-4 and later). Other drivers run in copy mode only (the step says so). Neither port may carry an address or a route.
- **Disk:** about 3 GB free (builds and recordings), plus about 3 GB for the legacy step's Docker images and 4.8 MB/s of recording for the carrier step.
- **The capture files** for `iqlatency` / `carrier --iq` (for example the professor's `rx2_20261130_192146.sc16`) are not in the repository: put them on the machine yourself.

### 2. Commands, in order

```bash
git clone https://github.com/ryan-air/IE421-G19-ADSB.git adsb && cd adsb
core/scripts/check-host.sh                       # what the host offers (isolcpus, governor, NIC timestamping, ...)
bench/lab/run.sh --preflight                     # check the default steps without running benchmarks
bench/lab/run.sh --quick --cpus 2,3              # 10-15 minutes: the whole default suite, short, to see it works
```

Pick two available cores from your allocation for `--cpus`. The examples use
2 and 3. On a shared machine, get the host owner's approval before using
`--tune` or dedicating ports to XDP. For optional runs, substitute actual
port names or the local capture path and add `--preflight` to check the
selected prerequisites first.

```bash
bench/lab/run.sh --cpus 2,3                                                   # host build test core demod transports
bench/lab/run.sh --cpus 2,3 --steps xdp --tx-port PORT_A --rx-port PORT_B     # sudo
bench/lab/run.sh --steps legacy --legacy-scenarios "50 200 1000 3000 10000"   # Docker
bench/lab/run.sh --cpus 2,3 --steps iqlatency --iq rx2_20261130_192146.sc16 --iq-format sc16q11
```

Each run prints the archive path after `copy back:`. From your own checkout,
substitute the lab host and the archive name for `LAB_HOST` and `RUN.tar.gz`.

```bash
scp LAB_HOST:adsb/bench/lab/runs/RUN.tar.gz .
python3 bench/lab/analyze.py RUN.tar.gz          # add --json for the raw numbers
```

`bench/lab/runs/` is ignored by git, so `git pull` on the lab machine never conflicts with results.
To test the analyzer locally without a Linux host, run
`python3 -m unittest discover -s bench/lab -p 'test_*.py'` from the repository root.

### 3. Time per step (estimates for a recent server; the quick run tells you the real ones)

| Step | Normal | `--quick` |
|---|---|---|
| `host` | seconds | seconds |
| `build` (three builds) | 5–10 min | same |
| `test` | 1–3 min | same |
| `core` | 8–12 min | 2–3 min |
| `demod` | about 1 min | seconds |
| `transports` | about 2 min | 20 s |
| `xdp` | about 5 min | 1 min |
| `legacy` | about 25 min (+6 min per extra scenario) | 5–8 min |
| `carrier` | 10 min recording + 1 min | 1 min |
| `iqlatency` | about 32 min | 1 min |

### 4. Matching results to the report

The section numbers below refer to the [engineering report](../../REPORT.md).
The maximum-speed runs compare optimized and naive builds at both fleet sizes.
Paced runs compare both builds at 3,000 aircraft, adding an unpinned control
when `--cpus` is set. At 10,000 aircraft only the optimized build runs paced.

| [Report section](../../REPORT.md) | Step | What `analyze.py` prints |
|---|---|---|
| §7.1 describe the host | `host` | `host.json` table (CPU, kernel, isolcpus, governor, SMT, hugepages, ...) |
| §6.1 speed in cycles/sample on AVX2 | `demod` | ns/sample per round, GHz and cycles/sample from `perf`, AVX2/AVX-512 flags |
| §6.5 same at 10,000 aircraft | `core` | per-frame cost, flat vs naive engine, at 10,000 aircraft |
| §6.7 saturation points on the host | `core` | dropped %, queue wait and sender lateness per offered rate; highest rate with < 0.1% loss |
| §7.3 Full, naive and unpinned builds | `core` (`--cpus` for the unpinned row) | decode+state p50/p99 and replay throughput, Δ vs full |
| §7.5 10,000-aircraft load (replay row) | `core` | replay frames/s and latency at 10,000 aircraft |
| §7.5 (`adsb-live` → feed → gateway rows) | `legacy` with `--legacy-scenarios "... 10000"` | the legacy report's 10,000 row |
| §6.6 / §7.4 all transports on one histogram | `transports`, `xdp`, shm ring from `core` | `send()` and send→recv p50/p99/p99.9, loss, cores busy, per transport |
| §3 / §6.6 AF_XDP zero-copy | `xdp` | the zero-copy rows, and the mode the kernel granted (or "not available on this NIC") |
| §3 G, §4, §6.8 final before/after table | `legacy` | the legacy report's before/after and inside-the-pipeline tables, with its stall check |
| §6.1 IQ sample → feed | `iqlatency` | `iqlatency/summary.md` from the host |

No step fills these (they need work beyond this suite): §7.2 tail analysis (perf sched / ftrace / bpftrace traces of each p99.9 and max), §7.3 PGO and single-swap ablation rows (extra builds), cycles/frame, §7.6 noisy-neighbor matrix (a neighbor load plus RDT for CAT/MBA), §6.12 render to pixels and browser frame rate, and §7.5's browser-render row.

### 5. Is the run trustworthy?

- `SUMMARY.md` (and `analyze.py`'s first table): every step `ok`, and the `test` step passed (unit tests, determinism, `gen.py --check`). A `--quick` run or a commit "with local changes" is marked as such: not for the report.
- **Release lag:** every paced replay in `core.log` prints `release lag`. A p99 above 1 ms means the host held the replay threads up; `analyze.py` marks those rows "unreliable tails (host stall)". Medians stand; tails do not. Pin (`--cpus`), tune (`--tune`), stop other work, rerun.
- `iqlatency` marks runs where the reader fell more than 25 ms behind (`STALL`) and leaves them out of p99.9 / max. The `legacy` report has its own stall banner.
- `transports` and `xdp` alternate the transports round by round, so compare them only within one run.
- With `xdp`, check the mode lines: `zerocopy mode` at both ends and `driver` attach, or the numbers are copy mode.

## Live RTL-SDR (outside the suite)

With `librtlsdr-dev` installed, the build includes the live RTL-SDR source, so the whole pipeline runs on the dongle (stop `rtl_sdr` or any other program using it first; Ctrl-C to stop; `--iq rtlsdr:SERIAL` picks a dongle by serial number):

```bash
core/build/release/tools/adsb-live --iq rtlsdr:0 --rtl-gain 40 --receiver LAT,LON --stats-every 10
```

The report's `source` line gives the tuner, actual rate and gain; its `iq` line the USB transfers dropped.

## The carrier step

```bash
# Supervisor's saved capture
bench/lab/run.sh --steps carrier --iq rx2_20261130_192146.sc16 \
  --iq-format sc16q11 --iq-rate 2400000 --receiver LAT,LON,ALT_M

# Separate lab run with an RTL-SDR
bench/lab/run.sh --steps carrier --receiver LAT,LON,ALT_M
```

- **What it does:** records 10 minutes (`--sdr-seconds`) at 2.4 MS/s, then runs `adsb-carrier` and `carrier-study.py --rx-drift 10 --types data/aircraft-types-by-hex.json`. The receiver's ppm is estimated from the aircraft, and its drift is removed.
- **Receiver position.** Pass the antenna's latitude, longitude and height above sea level in metres to `--receiver`. The carrier tool computes Doppler only when the track provides a recent position, altitude, ground speed and course.
- **Gain (`--sdr-gain`, default 30 dB):** the log reports the share of frames with clipped samples. Above 5% it warns: lower the gain, since clipping bends the phase of strong aircraft. Close to the antenna, too much gain matters more than too little.
- **An existing recording:** `--iq FILE` analyses it instead of recording: SigMF, or a raw file (`--iq-format`, default cu8; `--iq-rate`, default 2.4 MS/s).
- **Outputs.** The `carrier/` directory contains `messages.csv` (one row per successful carrier estimate), `aircraft.csv`, `study.txt` and `study.json`. The script deletes its own RTL-SDR recording after analysis unless you pass `--keep-iq`. The recording takes about 2.9 GB for 10 minutes and stays outside the archive. An existing input supplied via `--iq` stays in place.
- **Lost samples:** if `rtl_sdr` loses samples (USB), the log says so. Message times and Doppler around the gaps are then off.

For a longer study, run it at different times of day. The drift over a flight and differences between days come from comparing runs (Allan deviation in `aircraft.csv`).

## The iqlatency step

```bash
bench/lab/run.sh --steps iqlatency --iq rx2_20261130_192146.sc16 --iq-format sc16q11
bench/lab/run.sh --steps iqlatency --iq bench/lab/runs/RUN/carrier/capture.sigmf-meta   # replace RUN with a carrier run kept with --keep-iq
```

- **What it measures:** for replay blocks of 4,096, 16,384 and 65,536 samples (1.7, 6.8 and 27.3 ms at 2.4 MS/s), the time from a frame's last sample to its feed datagram being handed to the kernel (`adsb-live --batch-us 0`), and the subscriber's publish → applied time. Each run plays the same first 120 s at real time across five rounds with rotating block order. These timings start at the replay sample clock.
- **The model it is checked against:** half a block of waiting plus demodulating one whole block, with the demodulator's speed from an unpaced run on the same samples.
- **Stalls:** a run where the reader itself fell more than 25 ms behind its schedule was held up by the host. It is reported and marked, and left out of the p99.9 and max values.
- **`--cpus A,B`** pins `adsb-live`'s ingest and state threads.
- **What comes back:** `iqlatency/summary.md` (the table), `summary.json`, and every run's `adsb-live` and subscriber output. The recording itself is not copied.
- **The input:** the professor's capture of 2026-11-30 (SC16Q11, 2.4 MS/s) is what the laptop numbers in REPRODUCING.md used; copy it to the host yourself (it is not in the repository).

## The xdp step

The `xdp` step needs two ports, ideally on a NIC whose driver supports AF_XDP zero-copy (Intel `ice`, `i40e`, `ixgbe`, `igc`; Mellanox `mlx5`). The two ports are cabled to each other, port to port, with nothing else on them. To find candidates, list the ports and their drivers:

```bash
ip -br link
```

```bash
ethtool -i PORT
```

A candidate port shows no address in `ip -br addr`.

For the run only, the script does the following, and puts everything back on exit, including after Ctrl-C:

1. It gives the ports the test addresses 10.77.0.1 and 10.77.0.2.
2. It moves the receiving port into a network namespace. Then kernel UDP crosses the cable instead of short-cutting through the loopback device, so the kernel and AF_XDP paths are compared over the same wire.
3. It sets both ports to one queue and MTU 1500 if they are larger.

It refuses any port that is not a physical NIC port or that is in use: an IP address, a route, a bond or bridge, or the address you are logged in through. It also refuses if 10.77.0.0/24 is already used on the machine.

The step runs copy mode first, then zero-copy. If the driver cannot do zero-copy, the log says so and the copy-mode numbers stand. Then it runs at ten times the rate in the best mode that worked. The report line under each result says which mode the kernel granted at each end and whether the XDP program attached in driver or generic mode.

## Interpreting

- Compare transports only within one run. The suite alternates them round by round, so a change in machine load affects all of them alike.
- Check the p99 release lag in `core.log` against the same 1 ms threshold used by [analyze.py](analyze.py). Rerun stalled workloads before comparing tails.
- `send->recv` uses one clock on both ends (same host), so it needs no clock synchronization.

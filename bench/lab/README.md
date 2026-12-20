# Benchmark host suite

`bench/lab/run.sh` bundles Linux host, replay and transport engineering benchmarks in one directory and a `.tar.gz` archive. Use a quiet host for repeatable timing tails. The [Group 09 analytics experiments](../../REPRODUCING.md#synthetic-iq-demodulator-iq-live-ab-arbitration-carrier-frequency) have separate synthetic-truth and paired-capture procedures.

| Step | What it measures | Needs |
|---|---|---|
| `host` | CPU, kernel, NICs (driver, queues, timestamping), `check-host.sh --json` | nothing |
| `build` | release (with tests), bench (native + LTO), naive-baseline builds | compiler, CMake |
| `test` | unit tests, determinism check, `gen.py --check` (the numbers are only worth something if these pass) | build |
| `core` | microbenchmarks (JSON); replay throughput and pipeline latency at 3,000 and 10,000 aircraft (optimized vs naive build, pinned vs unpinned with `--cpus`); overload suite; saturation sweep (`adsb-live --publish` at 0.25–4 M frames/s); shared-memory ring at 10 k / 100 k / 1 M msg/s | build |
| `demod` | demodulator speed on a synthetic 150-aircraft, 40 s, 2.4 MS/s file, 5 rounds: ns/sample, and cycles/sample from `perf stat` | build; `perf` for counted cycles |
| `transports` | feed UDP transports over loopback: kernel `sendto()`, io_uring with and without SQPOLL | build (io_uring needs `liburing-dev`) |
| `xdp` | AF_XDP send and receive over a real NIC, copy and zero-copy mode, against kernel UDP in the same rounds | two unused NIC ports cabled to each other; sudo |
| `legacy` | Fall 2025 system vs new pipeline, frame → map in the browser (`bench/legacy/run.sh`, about 25 min; `--legacy-scenarios` adds e.g. 10000) | Docker with the compose plugin, about 3 GB of disk |
| `carrier` | transponder frequency study (plan §22.5): records 1090 MHz with an RTL-SDR, then every message's carrier frequency (`adsb-carrier`) and each aircraft's offset, drift and Allan deviation (`carrier-study.py`) | an RTL-SDR (`rtl-sdr` package) and `--receiver`; about 4.8 MB/s of disk while it runs |
| `iqlatency` | sample-to-wire latency of the live IQ pipeline per USB block size: an IQ recording played at real time into `adsb-live --iq`, the feed published to a subscriber (`core/scripts/iq-latency.py`, about 32 min) | an IQ recording of at least 2 minutes (`--iq FILE`) |

Default steps: `host build test core demod transports`, plus `xdp` when ports are given. `legacy`, `carrier` and `iqlatency` run only when asked for. A failing step does not stop the others. If the build fails, the steps that need it are skipped.

See the [dual Xeon benchmark report](../results/2026-12-20-xeon.md) for a worked example with [both UDP sweep directions](../results/2026-12-20-xeon-sweeps.csv) and [commands to repeat the sweeps](../results/2026-12-20-xeon.md#repeating-the-sweeps).

## Runbook for the lab machine

This runbook assumes a Git checkout on the lab machine. Each run produces one `.tar.gz` archive.

### 1. Prerequisites

- **OS:** Linux, kernel 5.9 or newer (AF_XDP with BPF links; io_uring SQPOLL). Ubuntu 24.04 has everything below in its default repositories. On Ubuntu 22.04, `cmake` is 3.22 (too old: the presets need 3.24; `pip install --user cmake` or the Kitware apt repository) and plain `g++` is GCC 11 (too old: install `g++-12`; the suite picks the newest `g++-1x` itself).
- **Packages** (Ubuntu/Debian):

  ```bash
  sudo apt-get install -y build-essential g++-12 cmake pkg-config git python3 liburing-dev ethtool iproute2 iputils-ping
  sudo apt-get install -y linux-tools-common linux-tools-$(uname -r)   # perf: counted cycles in the demod step
  sudo apt-get install -y docker.io docker-compose-v2                   # only for the legacy step (or Docker's own docker-ce + compose plugin)
  sudo usermod -aG docker $USER                                         # then log out and in again
  sudo apt-get install -y rtl-sdr librtlsdr-dev                         # only for the carrier step with a dongle
  ```

  Without `liburing-dev` the io_uring rows stay empty (everything else runs). The first build downloads googletest and Google Benchmark from github.com.
- **perf permission:** Ubuntu sets `kernel.perf_event_paranoid` to 4, which stops `perf stat` for a normal user; the demod step then estimates cycles from the CPU's maximum clock instead of counting them. To count them, for the run only: `sudo sysctl kernel.perf_event_paranoid=1` (it returns to the default at reboot, or set it back by hand).
- **AF_XDP zero-copy (xdp step):** two free ports, cabled port to port, on a NIC whose driver supports zero-copy: Intel `ice` (E810), `i40e` (X710/XL710), `ixgbe` (82599/X5x0), `igc` (I225/I226), Mellanox `mlx5` (ConnectX-4 and later). Other drivers run in copy mode only (the step says so). Neither port may carry an address or a route.
- **Disk:** about 3 GB free (builds and recordings), plus about 3 GB for the legacy step's Docker images and 4.8 MB/s of recording for the carrier step.
- **The capture files** for `iqlatency` / `carrier --iq` (for example the professor's `rx2_20261130_192146.sc16`) are not in the repository: put them on the machine yourself.

### 2. Commands, in order

```bash
git clone https://github.com/ryan-air/IE421-G19-ADSB.git && cd IE421-G19-ADSB    # later runs: git pull
core/scripts/check-host.sh                       # what the host offers (isolcpus, governor, NIC timestamping, ...)
bench/lab/run.sh --preflight --steps all --tx-port PORT_A --rx-port PORT_B --receiver LAT,LON --iq rx2_20261130_192146.sc16 --iq-format sc16q11   # prerequisites of every step; changes nothing (carrier needs the antenna position, iqlatency a recording)
bench/lab/run.sh --quick --cpus 2,3              # 10-15 minutes: the whole default suite, short, to see it works
```

Then the real runs. Pick two cores for `--cpus` that nothing else uses (not core 0); with `--tune 2-5` the suite applies `core/scripts/tune-host.sh` (governor, IRQs off those cores, ...) for the run and reverts it at the end (ask first on a shared machine):

```bash
bench/lab/run.sh --cpus 2,3                                                   # host build test core demod transports
bench/lab/run.sh --cpus 2,3 --steps xdp --tx-port PORT_A --rx-port PORT_B     # sudo
bench/lab/run.sh --steps legacy --legacy-scenarios "50 200 1000 3000 10000"   # Docker
bench/lab/run.sh --cpus 2,3 --steps iqlatency --iq rx2_20261130_192146.sc16 --iq-format sc16q11
```

Each run prints `copy back: bench/lab/runs/RUN.tar.gz` at the end. From your own laptop:

```bash
scp LAB_HOST:IE421-G19-ADSB/bench/lab/runs/RUN.tar.gz .
python3 bench/lab/analyze.py RUN.tar.gz          # the tables, per REPORT.md TODO (--json for the raw numbers)
```

`bench/lab/runs/` is ignored by git, so `git pull` on the lab machine never conflicts with results.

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

### 4. What fills which REPORT.md TODO

| REPORT.md `TODO (benchmark host)` | Step | What `analyze.py` prints |
|---|---|---|
| §7.1 describe the host | `host` | `host.json` table (CPU, kernel, isolcpus, governor, SMT, hugepages, ...) |
| §6.1 speed in cycles/sample on AVX2 | `demod` | ns/sample per round, GHz and cycles/sample from `perf`, AVX2/AVX-512 flags |
| §6.5 same at 10,000 aircraft | `core` | per-frame cost, flat vs naive engine, at 10,000 aircraft |
| §6.7 saturation points on the host | `core` | dropped %, queue wait and sender lateness per offered rate; highest rate with < 0.1% loss |
| §7.3 PGO and ablation (rows: full, naive, unpinned) | `core` (`--cpus` for the unpinned row) | decode+state p50/p99 and replay throughput, Δ vs full |
| §7.5 10,000-aircraft load (replay row) | `core` | replay frames/s and latency at 10,000 aircraft |
| §7.5 (`adsb-live` → feed → gateway rows) | `legacy` with `--legacy-scenarios "... 10000"` | the legacy report's 10,000 row |
| §6.6 / §7.4 all transports on one histogram | `transports`, `xdp`, shm ring from `core` | `send()` and send→recv p50/p99/p99.9, loss, cores busy, per transport |
| §3 / §6.6 AF_XDP zero-copy | `xdp` | the zero-copy rows, and the mode the kernel granted (or "not available on this NIC") |
| §3 G, §4, §6.8 final before/after table | `legacy` | the legacy report's before/after and inside-the-pipeline tables, with its stall check |
| §6.1 IQ sample → feed (laptop numbers today) | `iqlatency` | `iqlatency/summary.md` from the host |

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
- **`--receiver`:** the antenna's latitude, longitude and height above sea level in metres. Every message's Doppler is computed from it.
- **Gain (`--sdr-gain`, default 30 dB):** the log reports the share of frames with clipped samples. Above 5% it warns: lower the gain, since clipping bends the phase of strong aircraft. Close to the antenna, too much gain matters more than too little.
- **An existing recording:** `--iq FILE` analyses it instead of recording: SigMF, or a raw file (`--iq-format`, default cu8; `--iq-rate`, default 2.4 MS/s).
- **What comes back:** `carrier/messages.csv` (one row per message), `aircraft.csv`, `study.txt` and `study.json`. The raw IQ (about 2.9 GB for 10 minutes) is deleted after the analysis unless `--keep-iq`, and is never put in the `.tar.gz`.
- **Lost samples:** if `rtl_sdr` loses samples (USB), the log says so. Message times and Doppler around the gaps are then off.

For a longer study, run it at different times of day. The drift over a flight and differences between days come from comparing runs (Allan deviation in `aircraft.csv`).

## The iqlatency step

```bash
bench/lab/run.sh --steps iqlatency --iq rx2_20261130_192146.sc16 --iq-format sc16q11
bench/lab/run.sh --steps iqlatency --iq carrier/capture.sigmf-meta   # a carrier-step recording kept with --keep-iq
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
- `core.log` prints `release lag` for every paced replay. A p99 far above a few µs means the host stalled the threads, and that run's tails should not be trusted. Pin cores (`--cpus`), tune (`--tune`), and rerun.
- `send->recv` uses one clock on both ends (same host), so it needs no clock synchronization.

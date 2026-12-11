# Team Roles and How We Work

IE 421 Group 19. Read this before you start. It covers who owns what, what is left, and how a change gets into `main`.

- **The plan:** [README_UPDATES.md](README_UPDATES.md) (goals §2, priority tiers §3, timeline §19).
- **Build and test:** [SETUP.md](SETUP.md).

---

## Where we are

About 40% of the plan is done, and everything listed here is on `main` with CI passing.

| Area | What exists | Docs |
|---|---|---|
| Core pipeline (C++) | Mode S / ADS-B decoder, track state engine, `.adsbrec` record and deterministic replay, synthetic traffic generator with ground truth, live ingest from readsb (`adsb-live`) | [core/README.md](core/README.md) |
| Feed | Sequenced multicast feed (MoldUDP64-style) with retransmit and snapshot servers and a subscriber library; wire spec with generated C++/JS/Python; TLA+ model of gap recovery | [protocol/feed_spec.md](protocol/feed_spec.md), [spec/README.md](spec/README.md) |
| Web | WebSocket gateway: pushes the feed to browsers, runs the Fall 2025 map without a database | [gateway/README.md](gateway/README.md) |
| Synthetic IQ | `adsb-iqsynth`: the IQ an SDR would record for synthetic traffic, with Doppler, multipath, the radio horizon, collisions and receiver impairments; SigMF with per-message truth; readsb decodes it | [core/README.md](core/README.md#synthetic-iq-workstream-a-readme_updatesmd-224) |
| Demodulator | `adsb-demod`: IQ samples → CRC-checked Mode S frames; on the generator's files it decodes more messages than readsb (+10% on weak signals). `adsb-live --iq` runs the whole pipeline on IQ samples (block ring with counted drops) | [core/README.md](core/README.md#demodulator-workstream-a-readme_updatesmd-52) |
| A/B arbitration | Two receivers merged like an exchange's A/B feeds: each frame's first copy forwarded, per-line contribution, win margin, relative radio clock; `adsb-live --b-port` / `--iq-b`, `adsb-replay --arbitrate` | [core/README.md](core/README.md#ab-line-arbitration-workstream-b-readme_updatesmd-6) |
| Overload | Loss only at the input boundary and counted; publisher batching under load; tested at 0.5×, 2×, 10× saturation | [core/README.md](core/README.md#overload-semantics-workstream-f-readme_updatesmd-10) |
| Benchmark | Fall 2025 vs. new pipeline on the same traffic: frame → map in the browser 1.1–1.6 s → about 70–90 ms (median, laptop) | [bench/results/legacy-baseline/README.md](bench/results/legacy-baseline/README.md) |

Hardware timestamps are on hold. ITCH and camera fusion are still open. A/B arbitration is verified on simulated and synthetic IQ lines. Real A/B measurements need a second receiver. The demodulator cleared the 90% readsb-relative target on one real recording. A physical RTL-SDR run and USB transfer-size sweep are still open. The shared-memory ring, conflated feed, memory-model testing, io_uring transport and AF_XDP on both sides are implemented.

---

## Roles

The plan's tiers apply inside every role: **finish the Must items before starting Should items.** Sizes: S ≈ a few days, M ≈ 1–2 weeks, L ≈ 3+ weeks.

| Role | Owner(s) | Workstreams |
|---|---|---|
| 1. RF and demodulation | **Aniket** (`S-Anikett`) and **Philip** (`philipwestling`) | A, B |
| 2. Decoder, track state, exchange data | **Daniel** (`dsiegal11`) | C, D, J |
| 3. Feed transports and verification | **Ryan** (`ryan-air`) | E, F, H |
| 4. Measurement, isolation, UI, report | *Open until we have the benchmark hardware* | G, I, M7–M8 |

### Role 1: RF and demodulation (Aniket, Philip)

This is the largest open Must item: goal 1 of the plan ("own the wire") depends on it. Plan §5 and §6.

| Item | Tier | Hardware | Size |
|---|---|---|---|
| ~~Synthetic IQ generator with ground truth (extend `adsb-synth`, `core/include/adsb/sim/`)~~ **Done (Ryan):** `adsb-iqsynth`, see `core/README.md` (*Synthetic IQ*) | Must | None | M |
| **Professor's request (plan §22.4):** grow the IQ generator into a scenario generator for testing SDRs: many aircraft at different altitudes and positions, Doppler, multipath, refraction, per-aircraft transmitter frequency offset and drift, colliding replies; IQ in cu8/cs8/cs16/cf32 with SigMF truth; checked against readsb and MATLAB's ADS-B receiver. **Mostly done (Ryan):** the IQ generator and readsb cross-check; readsb decodes 98.8% of clean messages at 15–30 dB SNR, timestamps within 0.3 µs (`core/scripts/check-iq.sh`, CI). Mode A/C replies **done (Ryan):** generated from simulated SSR radars and demodulated (`adsb-iqsynth --modeac-rate`, `adsb-demod --modeac`, `adsb-live --iq-modeac`; 98.4% of clean 15–30 dB replies decoded with the right code at 2.4 MS/s, 0.17% wrong codes, in `core/scripts/check-demod.sh`). **MATLAB DF17 comparison and receiver diagnostics done (Philip):** see [MATLAB comparison](bench/matlab/README.md). **Aircraft transmit antenna (Philip):** optional top and belly mounts with configurable fuselage shadowing applied per path. See the [synthetic IQ model](core/README.md#synthetic-iq-workstream-a-readme_updatesmd-224). **Terrain (Philip):** optional elevation grids model diffraction on the direct path and on fixed-reflector legs. See the [ridge comparison](REPRODUCING.md#terrain-shadowing). Still open: terrain reflections, measured airframe patterns, and antenna diversity | Must | None | L |
| Transponder frequency-stability study (plan §22.5): per-message frequency estimate, Doppler and receiver error removed, grouped by aircraft and type. **Software done (Ryan):** `adsb-carrier` + `core/scripts/carrier-study.py`, checked against the generator (per-aircraft offsets within ~6 Hz, drifts within ~0.1 Hz/s, receiver drift removed; `core/scripts/check-carrier.sh`, CI). Still open: the study itself, on real recordings | Should | RTL-SDR at ≥ 2.4 MS/s, ideally a GPS-disciplined reference | M |
| SIMD demodulator (AVX2 / NEON) tested against the synthetic IQ; target ≤ 10 cycles/sample. **Mostly done (Ryan):** `adsb-demod` (`core/include/adsb/demod/`), scored against the generator's truth and readsb in CI (`core/scripts/check-demod.sh`): 1–20% more messages than readsb on the same files, +10% on weak signals, no false DF17. Speed: 6.1 ns per sample at 2.4 MS/s on a laptop core after profiling and four-wide SIMD (NEON / SSE2; output byte-identical throughout), against readsb's 5.35 ns on the same laptop. Still open: the 10-cycle (≈ 3 ns) target; what remains is mostly serial by construction | Must | None | L |
| **Real IQ sensitivity (Philip):** recovered 95.82% of readsb’s frames on the professor’s 13.5-minute capture, clearing the 90% target. See the [November 30 comparison](REPRODUCING.md#november-30-real-iq-results). Still open: live RTL-SDR run and USB transfer-size sweep | Must | RTL-SDR (the Fall 2025 Pi setup), for the live tests | M |
| ~~SDR → IQ ring overload boundary: drop and count (see the overload table in `core/README.md`)~~ **Done (Ryan):** `adsb-live --iq` reads IQ through a block ring that drops and counts whole blocks when the demodulator falls behind; the demodulator is told of each gap (`core/include/adsb/ingest/iq_source.hpp`, `scripts/check-iq-live.sh` in CI). **Done (Ryan):** live RTL-SDR source behind the same ring: `adsb-live --iq rtlsdr[:INDEX|:SERIAL]` with `--rtl-gain/--rtl-freq/--rtl-ppm/--rtl-agc/--rtl-bias-tee` (librtlsdr `read_async`; callback copies each transfer into the ring or drops and counts it; USB error, unplug or stall → exit 1), `core/include/adsb/ingest/rtl_device.hpp`, tested with a test device that plays a file (`tests/test_rtl_source.cpp`, `check-iq-live.sh`); CI compiles the librtlsdr code. Not yet run on a dongle (see the live RTL-SDR item above) | Must | None | S |
| ~~A/B line arbitration: `adsb-synth --lines 2` already simulates two receivers with independent loss~~ **Done (Ryan):** `Arbiter` (`core/include/adsb/ingest/arbiter.hpp`) in `adsb-live` (two readsb lines `--b-port`, or two IQ inputs `--iq-b`) and `adsb-replay --arbitrate`; per-line contribution, win margin, relative radio clock; outages via `adsb-synth --outage`. Checked against ground truth and two synthetic IQ receivers (`core/scripts/check-ab.sh`, CI job `ab`). Real two-receiver numbers still need a second RTL-SDR | Should | None now; a second RTL-SDR for real data | M |
| **Aircraft database lookup (plan §22.7):** ICAO address → type, year built; group the frequency study by type, age and operator. **Done (Ryan, PR #42, merged):** tar1090-db via `core/scripts/fetch-aircraft-db.sh`, `carrier-study.py --aircraft-db` | Must | None | S–M |
| **Receiver calibration from ATSC (plan §22.7). Correction documented:** the carrier study uses the professor's reported −0.084 ppm (PR #42). See the [method and study commands](REPRODUCING.md#atsc-receiver-calibration). Recalculating the calibration requires the individual pilot readings | Must | None | S |
| **RX1 vs RX2 comparison (plan §22.7)** on the professor's two-channel capture: per-frame signal difference, noise floor, inter-channel phase vs reported bearing. Time-critical | Should | His capture | S–M |
| **RF classification (plan §22.7):** type, class or age from the signal alone; flag an address whose RF signature changes | Should | None (more real IQ helps) | M |
| **Track-aided detection (plan §22.7):** predict each tracked aircraft's next bits and carrier frequency, detect below the normal threshold; false accepts scored with an oracle | Should | None | M–L |

Start with: `core/include/adsb/sim/synth.hpp` (the generator and its reception model), `core/include/adsb/modes/` (the decoder the demodulator feeds), plan §5.1–5.3.

### Role 2: Decoder, track state, exchange data (Daniel)

Plan §7, §8 and §14.

| Item | Tier | Hardware | Size |
|---|---|---|---|
| ~~Decoder gaps: TC 29/31, Comm-B (BDS), optional single-bit error correction~~ **Done (Ryan):** TC 29 target state (DO-260B), TC 31 operational status (versions 0–2), Comm-B registers 1,0 1,7 2,0 3,0 4,0 5,0 6,0 inferred from their format rules (values only when one register fits; kept apart from the ADS-B fields), optional single-bit repair for DF17/18 (`--fix` on `adsb-replay` / `adsb-live`). **Also done (Ryan):** Comm-B BDS 6,0 heading and IAS in the track state for aircraft without ADS-B air data (two agreeing replies, `flags.kAirDataCommB`), and NACp, SIL and NUCp on the feed (bytes 68–70). Still open: TC 29 subtype 0, DF19, BDS 5,0 | Must | None | M |
| ~~Find out why our decoder reports about 8% more positions than readsb (`bench/results/legacy-baseline/README.md`, item 7)~~ **Done (Ryan):** a counting artifact: readsb reports surface positions as SBS `MSG,2`, and only `MSG,3` was counted. With both, ours has 0.3–0.4% fewer, all frames readsb repaired with its single-bit correction; every other position matches one to one (`bench/legacy/compare-positions.sh`) | Must | None | S |
| ~~≥ 99.9% agreement with readsb on real traffic; settle the GNSS-height unit question (`core/include/adsb/modes/decoder.hpp`)~~ **Done (Ryan):** on 40 min of the professor's capture every field readsb prints agrees (1.15 M values); 99.93% of our positions are readsb's and 99.998% of readsb's are ours, after porting readsb's CPR pair windows, 10-minute local decoding and source ranking, and keeping an expired track's last position as the reference for the aircraft's next track (`bench/legacy/README.md`, On real traffic). GNSS height: the 25 ft encoding (ours, readsb) is right, pyModeS's metres is not | Must | Real recordings (OpenSky or our receiver) | S–M |
| ~~Populate `nic`; decide heading and airspeed for feed v1 (`protocol/feed_spec.md` §5)~~ **Done (Ryan):** feed v1: `TrackUpdate` is 72 bytes with `heading_cdeg`, `airspeed_kt` (TAS/IAS and true/magnetic flags) and `adsb_version`; `nic` is populated with readsb's rules (type code + TC 31 NIC-A/C + position NIC-B); `adsb-synth --avionics` generates mixed versions and NIC for tests | Must | None | S |
| Nasdaq ITCH 5.0 L3 order book through our MoldUDP64 stack; target ≥ 20 M msg/s per core | Could | None (public sample files) | L |
| **Trajectory prediction (plan §22.7):** SIDs/STARs at O'Hare and Midway from history (e.g. LSTM) against the Kalman cone; train and test on the 5-day capture | Could | None | M–L |
| **Aircraft GNSS accuracy preview (plan §22.7):** scatter of parked aircraft's positions vs their NACp | Could | None | S |

Start with: `core/README.md` (decoder and engine sections), `core/tests/test_decoder.cpp`, plan §7.

### Role 3: Feed transports and verification (Ryan)

Plan §9.3–9.4, §10.2 and §12.

| Item | Tier | Hardware | Size |
|---|---|---|---|
| ~~Shared-memory broadcast ring (same-host IPC); target p99 < 500 ns~~ **Done:** p99 209 ns at 100 k msg/s on the laptop, see `core/README.md` | Should | None | M |
| ~~Conflated feed: latest state per aircraft at about 10 Hz; the gateway subscribes to it~~ **Done:** `--conflate` on `adsb-live` / `adsb-publish`; point the gateway's `--feed` at it | Should | None | M |
| ~~Memory-model testing of the lock-free rings~~ **Done:** GenMC models of both rings with 20 mutants, `adsb-ring-stress` on x86 and ARM in CI, see `spec/memory-model/README.md` | Should | None | M |
| ~~AF_XDP transport~~ **Done, both sides:** publisher `--transport xdp`; subscriber `--rx xdp` (an XDP program, loaded without libbpf, redirects the feed into an XSK: send → recv p50 1.13 µs vs 1.71 µs through the kernel socket, veth copy mode); tested over a veth pair in CI, see `core/README.md`. Still open: zero-copy numbers on a NIC that supports it (perhaps the lab machine: `bench/lab/run.sh --steps xdp`, see `bench/lab/README.md`) | Should | Zero-copy needs the NIC | L |
| Hardware timestamps and PTP across two hosts | Should | Benchmark host and NIC | L |
| ~~io_uring transport~~ **Done:** `--transport uring` on `adsb-publish` / `adsb-live`, `adsb-tx-bench`, see `core/README.md`; ~~deterministic simulation testing~~ **Done:** `adsb-dst`, per-push and nightly sweeps in CI, see `core/README.md` | Could | None | M each |

Start with: `core/include/adsb/feed/`, `protocol/feed_spec.md`, `spec/`.

### Role 4: Measurement, isolation, UI, report (open)

Most of this waits for the benchmark host. Until then, anyone with spare time can take the items marked "None".

| Item | Tier | Hardware | Size |
|---|---|---|---|
| Set up and tune the benchmark host (`core/scripts/tune-host.sh`); rerun every benchmark there (laptop tail latencies are unreliable). The whole suite is one command: `bench/lab/run.sh` (see `bench/lab/README.md`) | Must | Benchmark host | M |
| Full benchmark report: 10,000-aircraft load, tail analysis (explain every p99.9 outlier class), PGO and ablation table | Must | Benchmark host | L |
| ~~Fold the gateway's map shim into `ads/app.js`, fix the map tiles' API key, update `README.md` and `PROJECT_REPORT.md`~~ **Done:** `ads/app.js` takes the live feed itself (polls the Fall 2025 server as before); Esri dark tiles, no key; new `README.md` for the project (the original is `FALL2025_README.md`); `PROJECT_REPORT.md` marked as the Fall 2025 report. **Also done (Ryan):** the 3D globe takes the same live feed (`ads/live-feed.js`, shared with the 2D map) | Should | None | S–M |
| Noisy-neighbor isolation matrix (CAT/MBA) | Should | A CPU with RDT | M |
| Minimal camera fusion (plan §13), now aimed at the professor's overlay (plan §22.7): camera orientation from landmarks matched to satellite imagery, ADS-B tracks projected into the video, each aircraft labelled with its ADS-B and RF parameters | Should | The professor's cameras (four bought) | M–L |
| Contrail localisation of aircraft without ADS-B; accelerated detection on the Alveo U55C (Vitis AI 2.5) (plan §22.7) | Could | Cameras; U55C access | L / M |
| Final report, demo video, reproducible-run instructions | Must | None | M |

### Shared

- **Feed spec:** review `protocol/feed_spec.md`, especially the open questions in §5, then freeze it as v1.
- **Everyone:** run `core/scripts/check-host.sh --json` and share the output.
- **Waiting on Prof. Lariviere** (asked on Discord):
  - the benchmark Linux host with a hardware-timestamping NIC;
  - OpenSky research access;
  - exchange pcaps;
  - whether he has an ADS-B receiver.

  Asked again on 2026-11-19 together with the reply to his feedback (plan §22). Hardware and data list: plan §22.6.

  Roles 3 and 4 depend most on these.

---

## How to contribute

**Nobody pushes to `main` directly.** Every change goes through a pull request, which **all three other teammates review**. After everyone has approved and CI is green, **a reviewer (not the author) merges it.**

### 1. Start from an up-to-date `main`

```bash
git checkout main
git pull origin main
git checkout -b demod/synthetic-iq          # role/topic, short and descriptive
```

Branch names: `<area>/<topic>`, for example `demod/synthetic-iq`, `decoder/tc31`, `feed/shm-ring`, `report/tail-analysis`.

### 2. Make the change, with tests

- **Code changes need tests:**
  - decoder changes need test vectors;
  - feed or engine changes need unit tests, plus an end-to-end check where it applies.
- **Run the checks** from [SETUP.md](SETUP.md) before pushing:
  - the C++ tests in at least the `debug` and `asan` presets;
  - the gateway tests if you touched `gateway/`;
  - `python3 protocol/gen.py --check` if you touched the protocol.
- **CI builds with GCC and Clang at `-Werror`.** GCC catches warnings Clang does not, so if you develop on a Mac, expect CI to flag a few.
- **Feed format changes:** edit `protocol/schema/feed_v1.json` only, then run `python3 protocol/gen.py`. Never edit the generated files.
- **Never commit** secrets, `.env` files, large recordings, or build output.

### 3. Commit

Small, focused commits with a message that says what changed and why:

```bash
git add -p                                   # review each hunk you stage
git commit -m "Add a synthetic IQ generator with ground truth" -m "Generates 2 MS/s IQ for Mode S frames from adsb-synth traffic ..."
```

The first line is a short summary in the imperative ("Add …", "Fix …"). After a blank line, explain what changed and why: what you measured, and what you checked.

### 4. Push and open a pull request

```bash
git push -u origin demod/synthetic-iq
gh pr create --base main --fill             # or open it on github.com
```

In the PR description, include:
- what changed and why;
- how you tested it (commands, results, numbers with their caveats);
- anything reviewers should look at closely, and anything not done yet.

Request a review from all three other teammates.

### 5. Review

- **Everyone else reviews every PR,** within about two days if possible. Read the diff, run it locally if it touches something you know, and either approve or leave specific comments.
- **The author answers every comment,** pushes fixes to the same branch, and re-requests review.
- **Approve when:**
  - the change does what the description says;
  - it has tests;
  - CI is green;
  - you would be comfortable maintaining it.

### 6. Merge

- **Who merges:** once **all three reviewers have approved** and **CI is green**, one of the reviewers merges, never the author.
- **How:** use **"Squash and merge"** for most PRs, so `main` gets one clean commit per change.
- **After merging:** delete the branch.

If `main` moved while your PR was open, update your branch before the merge:

```bash
git checkout demod/synthetic-iq
git fetch origin
git rebase origin/main                       # fix any conflicts, rerun the tests
git push --force-with-lease
```

### Rules of thumb

- **Keep PRs small.** One feature or fix per PR is much easier to review than a month of work at once.
- **Ask before taking work in someone else's role.** If you are blocked on another role, say so in the PR or on Discord.
- **Report numbers honestly:** say where they were measured (laptop or benchmark host) and what they leave out.

# ADS-B Signal Recovery and Aircraft Tracking

**IE 421 · Group 09 · University of Illinois Urbana-Champaign** · Advised by Prof. David Lariviere

## About

We recover weak and overlapping ADS-B broadcasts from 1090 MHz radio samples using a C++20 decoder, interference cancellation and two-channel beamforming. The IQ Workbench simulates signal collisions, and a 3D map replays recorded flights with six-second forecasts.

[Try the demos](#get-started) · [Measured results](#measured-results) · [Reproduce the experiments](REPRODUCING.md)

### A missing helicopter report over Chicago

In our December 14, 2026 recording, two position reports from helicopter **N4174L** arrived 944 milliseconds apart. We aligned and added the signals from two channels of one Pluto+ radio. At **173.079 seconds**, the decoder found a [position report](bench/matlab/beamforming/dec14-helicopters-rf.jsonl#L464-L468) that neither channel had decoded alone. It split the gap into 518 ms and 426 ms.

Across both helicopters, beamforming recovered **62 additional messages**, bringing the [December 14 replay](bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows) from **745 to 807 distinct broadcasts (+8.3%)**. We counted each broadcast once when the C++ decoder read it on either or both channels. N4174L gained 20 messages and N145MC gained 42.

We used the antenna spacing and orientation estimated from December 9 recordings to steer the beam during gaps in the original analysis. The 62 additions included 27 position reports, 28 velocity reports and seven other messages. A second decoder in MATLAB reproduced all 62 on the combined samples. MATLAB also decoded one on RX2 alone, leaving 61 additions under the stricter check across both decoders.

We used three other aircraft to estimate the camera's orientation and focal length in a 4K skyline video. N4174L's projected position fell within 10 pixels of a moving light in 100 of 104 sampled frames. The visual identification remains provisional.

## Measured results

A broadcast heard on both channels counts as one transmission and two detections. A **clean** decode uses no bit repair. Simulations give us the exact messages and times to check against. For recordings, we compare payloads and arrival times across decoders or receivers.

| Experiment | What we found |
|---|---|
| [Single-channel decoding, Nov 30](REPRODUCING.md#november-30-real-iq-results) | Our C++ receiver matched **98.42%** of readsb's ADS-B extended squitter (DF17) messages (76,877 of 78,113) and 95.82% of its Mode S frames overall. |
| [Two-channel coverage, Dec 9](bench/coherent/DEC09_BATCH.md#what-each-receiver-contributed) | Across 25 paired recordings spanning 43 min 24 s, we counted **610,361 distinct clean DF17 broadcasts** from 544 aircraft addresses. RX2 contributed 127,890 broadcasts that RX1 missed, a 26.5% increase over RX1 alone. |
| [Overlapping messages, Dec 9](bench/coherent/DEC09_BATCH.md#why-bounded-repair-skipped-nine-clean-replies) | After repairing a weak bit, the decoder sometimes skipped the start of the next message. Extending the overlap search restored **all nine missed messages**. With bounded repair enabled, the decoder retained all 806,828 clean DF17 detections across 50 files. |
| [Interference cancellation](core/bench/RECOVERY_COMPARISON.md) | Subtracting decoded signals and searching again raised matches from **4,723 to 4,797** of 6,815 simulated DF17 broadcasts, with zero unmatched DF17 outputs. All 74 additions overlapped other signals. On a Dec 14 RX1 excerpt, other receivers corroborated 10 of 122 additional candidates. The other 112 remain unresolved. |
| [Six-second forecasts](bench/results/kalman-forecast-pilots/turn-default/README.md#accuracy-and-calibration) | We compared 1,350 forecasts with later ADS-B positions on Nov 30 and Dec 8. Adding a turn-aware model with fallback to the gateway predictor reduced the 95th percentile of horizontal error from **90.95 m to 71.22 m**. |
| [Feed latency](REPRODUCING.md#iq-into-the-live-pipeline) | We replayed two minutes of Nov 30 radio data in 1.7 ms blocks on an M2 laptop. Median latency from the last sample of a frame to UDP submission was **1.09 ms**. |

## Get started

The demos use saved replay data and generated radio samples. You can run both without a radio, private recordings, MATLAB or a database.

On macOS or Linux, install [CMake 3.24+ and a C++20 compiler](SETUP.md#2-install-prerequisites), Python 3.9+, Node.js 22+ with npm, `curl` and `lsof`. Start the dashboard from the repository root.

```bash
./start.sh
```

The first launch downloads the original Spring 2025 dashboard by Group 05 and its dependencies, builds the C++ tools and starts Group 09’s [dashboard and IQ Workbench](bench/group05/README.md#launch). Later launches reuse that build. Run `./stop.sh` to stop the services.

- **Replay the helicopter pass.** Open the [helicopter map](http://127.0.0.1:8001/?demo=helicopters) to see all 62 extra replies. Follow the [demo script](bench/group05/README.md#helicopter-demo-script) to watch N4174L’s counter go from **+9 to +10** at **173.079 s**. Use **Next event** to step through recovered messages and forecast comparisons.
- **Simulate overlapping signals.** Open the [IQ Workbench](http://127.0.0.1:8765/), keep **C++ generator**, choose **Scheduled collisions** and click **Run scenario**. Expect 6 of 9 matches. Switch to **Radio horizon** and run again. Changing the propagation model brings a low aircraft into range for a seventh match. [Standalone setup and walkthrough](bench/iq-gui/USER_GUIDE.md)

<details>
<summary>Run the 150-aircraft recovery comparison from the command line</summary>

This experiment needs only CMake, a C++20 compiler and Python. Run from the repository root.

```bash
cmake -S core -B core/build/recovery -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF
cmake --build core/build/recovery --parallel 4 --target adsb-iqsynth adsb-demod adsb-sic
python3 core/bench/recovery_comparison.py core/build/recovery/tools --synthetic
```

The [five decoder configurations](core/bench/RECOVERY_COMPARISON.md#what-changed-between-runs) process the same 12 seconds of simulated traffic. Compare `matched`, `unmatched` and the counts for overlapping signals in the JSON output. To change the traffic or radio conditions, [generate and score your own scenario](REPRODUCING.md#synthetic-iq-generator).

</details>

## How it fits together

- **Generate or record.** The [C++ and MATLAB generators](bench/iq-gui/GENERATOR_COMPARISON.md) produce in-phase and quadrature (IQ) samples and a SigMF record of each transmission. [Recorded IQ](bench/coherent/RECORDINGS.md) preserves the amplitude and phase needed to measure signal strength, carrier frequency and channel alignment.
- **Decode and combine.** The [C++ receiver](core/README.md) finds Mode S messages and checks proposed bit repairs against the message checksum and known aircraft addresses. We merge duplicate reports across channels. [Beamforming](bench/coherent/TRACK_PASS.md) also combines the underlying samples using phase estimates from earlier replies. Absolute bearing from phase alone remains unverified.
- **Track and replay.** The track engine accepts decoded messages, including [Beast captures](core/README.md#importing-a-beast-capture). A [UDP feed](protocol/feed_spec.md) and [WebSocket gateway](gateway/README.md) deliver live or replayed tracks to the [Cesium dashboard](bench/group05/README.md). The map shows forecasts and potential conflicts for research and demonstration.

## Project documentation

| Topic | Guides and evidence |
|---|---|
| Setup and tests | [Team setup](SETUP.md) · [Analytics checks](SETUP.md#analytics-checks) · [Build and test suites](REPRODUCING.md#build-and-test-suites) |
| Receiver comparisons | [MATLAB](bench/matlab/README.md) · [Decoder cross-checks](bench/crosscheck/README.md) · [Three-receiver study](bench/coherent/DEC14.md) |
| Radio measurements | [Transponder frequency](core/README.md#transponder-frequency-study-readme_updatesmd-225) · [Dec 8 receiver timing](REPRODUCING.md#december-8-paired-capture) · [Signal combining](REPRODUCING.md#offline-ab-iq-diversity) |
| Feed and performance | [Deterministic replay](REPRODUCING.md#determinism) · [Verification models](spec/README.md) · [Latency measurements](REPRODUCING.md#iq-into-the-live-pipeline) · [Lab benchmarks](bench/lab/README.md) |
| Project background | [Report](REPORT.md) · [Research plan](README_UPDATES.md#current-analytics-plan) · [Professor feedback](PROFESSOR_FEEDBACK.md) · [Team and workflow](TEAM.md) |

## History and reuse

Group 09 inherited the Fall 2025 tracker by Saksham Gupta and Apoorv Sagar Pitta. Its [README](FALL2025_README.md), [report](PROJECT_REPORT.md), [archived UI](archive/fall-2025/README.md) and [benchmark results](bench/results/legacy-baseline/README.md) document that system. The [dashboard credits](bench/group05/README.md#existing-work-reused) describe the separate Spring 2025 renderer and optional database integration. See [NOTICE](NOTICE) and the [Apache License 2.0](LICENSE) for attribution and reuse.

# ADS-B signal recovery and aircraft tracking

**Final report draft · IE 421 · Fall 2026 · Group 09**

University of Illinois Urbana-Champaign · Advised by Prof. David Lariviere

[Results](#measured-results) · [Team contributions](#team-contributions) · [Run the demos](#get-started) · [Reproduce the experiments](REPRODUCING.md)

## Introduction

Aircraft use [Automatic Dependent Surveillance–Broadcast (ADS-B)](https://www.faa.gov/air_traffic/technology/equipadsb/capabilities/ins_outs) to broadcast their identity, position and velocity. A receiver builds a track from a sequence of these messages. Weak signals and overlapping transmissions can leave gaps in that track.

We built a system that turns 1090 MHz radio samples into aircraft tracks on a live map. Our goal was to recover more valid messages while keeping track updates accurate and timely. A C++20 receiver decodes the signals, a tracking engine estimates each aircraft’s motion, and a browser dashboard displays live and recorded traffic.

We evaluate recovery methods by running them on the same radio samples. In simulation, we know exactly what each aircraft transmitted and when. With recorded traffic, we check recovered messages against other receivers and decoders. We also measure processing latency and compare our predictions with later position reports.

## How it fits together

The [Fall 2025 system](FALL2025_README.md) received already decoded text messages. By that point, the pulses from a missed transmission were gone. We moved the starting point back to the waveform so we could test different receivers on exactly the same signal.

### From two antennas to stored samples

The [course receiver](SETUP.md#receiver-data) was a HamGeek Pluto+ software-defined radio tuned to 1090 MHz. Its **AD936x** transceiver converts the received radio signal to baseband and digitizes two components, in-phase (I) and quadrature (Q). Each complex sample preserves amplitude and phase. The [AD9361 receiver description](https://www.analog.com/en/products/ad9361.html) illustrates this architecture. The capture notes identify the chip family only.

On the digital side of the radio, the **[Zynq-7020 (XC7Z020)](https://docs.amd.com/r/en-US/ug585-zynq-7000-SoC-TRM/Introduction?contentId=SjQeLB_~DOGhzWyHRNyyaQ)** combines two Arm Cortex-A9 cores and programmable logic (FPGA). Our software begins at the [capture files](REPRODUCING.md#real-iq-demodulator-comparison) supplied by our advisor. All the decoding and beamforming reported here ran on host computers.

In our [dual-channel recordings](bench/coherent/RECORDINGS.md), the Pluto+ channels RX1 and RX2 share a sample clock. Each stream holds 2.4 million complex samples per second, with signed 12-bit I and Q values stored in two 16-bit words (SC16Q11). The shared clock lets us line up the samples. Different antenna paths still shift the phase. To compare messages with an independent RTL-SDR receiver, we estimate the offset and drift between the two radios’ clocks.

### From pulses to a track

We focused on [1090 MHz extended squitter messages in downlink format 17](https://mode-s.org/1090mhz/content/ads-b/1-basics.html) (DF17). Each starts with an 8 µs preamble followed by 112 one-microsecond bits. In [pulse-position modulation](https://mode-s.org/1090mhz/content/introduction.html), a pulse in the first half of a bit represents one, and a pulse in the second half represents zero. At our sample rate, a half-bit spans just **1.2 samples**. The [demodulator](core/src/demod/demod.cpp) tries fractional start times and weights each sample by how much it overlaps each half-bit.

The aircraft address identifies the track. The message type tells the [decoder](core/src/modes/decoder.cpp) whether to read identification, position or velocity. Airborne positions use [Compact Position Reporting](https://mode-s.org/1090mhz/content/ads-b/3-airborne-position.html) (CPR). The [track engine](core/include/adsb/state/track_engine.hpp) resolves a position from a recent even and odd pair, or from one report and a nearby reference position. It timestamps position and motion separately so a late velocity report cannot overwrite a newer velocity.

The live path publishes track changes over a [sequenced UDP feed](protocol/feed_spec.md). A [Node.js gateway](gateway/README.md) forwards updates over WebSockets to the [Cesium dashboard](bench/group05/README.md). The dashboard can also read saved results directly, so readers can inspect individual messages without a radio.

### Recovering weak and overlapping messages

| Method | What we used | How we checked it |
|---|---|---|
| [Weak-bit repair](core/include/adsb/demod/bit_posterior.hpp) | Rank uncertain bits by the evidence in the two pulse halves. A recently verified callsign can favor a repeating bit. A track built from unrepaired reports can constrain a damaged position. | A repaired DF17 must pass the cyclic redundancy check (CRC) and match a known aircraft. Repairs cannot refresh the reference used to justify later repairs. |
| [Successive interference cancellation](core/tools/adsb_sic.cpp) (SIC) | Reconstruct a decoded signal, fit it to the samples, subtract it and search the remaining waveform for another message. | Compare with the same decoder on the original samples. Verify each additional payload and arrival time against simulation truth or look for a matching observation on another channel. |
| [Two-channel beamforming](core/scripts/coherent_iq.py) | Normalize each channel by its noise level, rotate RX2 to align its phase with RX1 and add the samples. Try equal weights and 4:1 or 16:1 in either direction. | Keep the original channel decodes. Count a new payload only once across weights and compare with magnitude combining, which discards phase. |

## Measured results

### How many messages did we recover?

A **clean** decode uses no bit repair. A broadcast heard on both channels counts as two detections and one distinct transmission. Each comparison below has a different baseline.

| Experiment | Baseline | Result |
|---|---|---|
| [Nov 30 · One channel](REPRODUCING.md#november-30-real-iq-results) | readsb decoded 78,113 DF17 messages in 13.5 minutes. | C++ matched **76,877 (98.42%)** by exact payload within four samples after clock alignment. Across all Mode S formats the match rate was 95.82%. This measures agreement with readsb. |
| [Dec 9 · Two channels decoded separately](bench/coherent/DEC09_BATCH.md#what-each-receiver-contributed) | RX1 decoded 482,471 clean DF17 messages in 43 min 24 s. | RX2 contributed 127,890 more after removing duplicates. Together they yielded **610,361 (+26.5%)** from 544 aircraft addresses. |
| [Dec 14 · Two channels combined before decoding](bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows) | Decoding each channel separately and merging duplicates yielded 745 distinct DF17 messages from two helicopters during seconds 24–288. | Combining the samples raised the total to **807 (+8.3%)**. The 62 additions included 27 position, 28 velocity and 7 other messages. |

<details>
<summary>How we verified the 62 additional messages in the two-channel replay</summary>

**How the full pass was scored.** Each helicopter contributed 44 six-second windows. [Earlier shared replies](bench/coherent/track_phase.py) provided enough phase information for 19 of the 88 windows. For the remaining 69, we used the [antenna geometry fitted on December 9](bench/coherent/RECORDINGS.md#which-lab-antenna-was-rx1) and recent positions to predict the difference in path length to the antennas. [Steering](bench/coherent/recover_geometry.py) used only earlier fixes from the original channels. We kept windows with no usable steering estimate in the baseline.

| Helicopter | Either channel | Added using earlier replies | Added using geometry | Full-pass total | Gain |
|---|---:|---:|---:|---:|---:|
| N4174L | 497 | 11 | 9 | 517 | 4.0% |
| N145MC | 248 | 9 | 33 | 290 | 16.9% |
| **Both** | **745** | **20** | **42** | **807** | **8.3%** |

**How we ruled out duplicates.** We merged identical payloads from RX1 and RX2 within 1.67 µs. For a proposed beam addition, we searched a wider interval. If either channel or a previously counted beam contained the same payload within ±200 µs, we excluded the duplicate.

**Why 62 or 61?** MATLAB reproduced all 62 messages on the same combined samples. The later geometry experiment excluded anything MATLAB could also read on a single channel. Applying that rule to the first experiment removes one RX2 match, leaving **61 additions (+8.2%)**. The separate RTL-SDR corroborated six of the 42 geometry additions. [Recount the saved events](DEMO_EVIDENCE.md#how-the-helicopter-counts-were-checked)

**One recovered position.** The [radio log](bench/matlab/beamforming/dec14-helicopters-rf.jsonl#L464-L468) shows a 944 ms gap between two position reports from N4174L. Combining the signals revealed another position report between them. Velocity reports also arrived during this interval.

```text
N4174L      172.561 s                 173.079 s             173.505 s
Position        ●──────── 518 ms ─────────◆────── 426 ms ────────●
Source     Both separately          Combined signal             RX2
```

The recovered frame was `8FA4F1105882A76F730FB312981F`. Address `A4F110` identifies N4174L. Type code 11 marks an airborne position, and the [altitude field](core/src/modes/altitude.cpp) gives **1,300 ft of pressure altitude**. Five earlier shared replies supplied the phase estimate. Adding magnitudes also recovered this frame, so the example alone cannot isolate the benefit of phase alignment. The [map marker](bench/matlab/beamforming/helicopter-map.mjs) interpolates between fixes.

</details>

### What simulation let us verify

We generated 12 seconds of traffic from 150 aircraft with noise, frequency offsets and overlapping transmissions. The [generator](bench/iq-gui/GENERATOR_COMPARISON.md) saves each rendered transmission’s bits and time in SigMF metadata. We ran five configurations on identical samples, matching each decoded DF17 at most once to one of **6,815** simulated broadcasts within four samples.

| Decoder configuration | Exact matches | Unmatched outputs |
|---|---:|---:|
| Clean | 4,463 | 0 |
| Bounded weak-bit search | 4,686 | 0 |
| Default, including clean-track position checks | 4,723 | 0 |
| Default plus experimental Kalman repair | 4,728 | 0 |
| Default plus SIC | **4,797** | **0** |

The last two rows are separate experiments. All **74** additions from SIC overlapped another signal. On [December 14 RX1, seconds 120–288](core/bench/RECOVERY_COMPARISON.md#december-14-replay), SIC added 122 candidates. The other Pluto+ channel or the RTL-SDR corroborated ten. The remaining **112 are unresolved**. We cannot infer a field error rate from the simulation.

We also used the recordings to check the simulator. After estimating the effect of aircraft motion and receiver clock error, we found a [group of 30 out of 105 aircraft](core/README.md#transponder-frequency-study-readme_updatesmd-225) with carrier offsets of +33 to +224 kHz on November 30. The resulting simulation settings approximated the main frequency spread on December 9, but produced [more than twice the observed DF17 rate](bench/coherent/DEC09_BATCH.md#traffic-and-carrier-measurements). That difference affects how often messages overlap.

### How we checked weak-bit repair

In a [callsign test](DEMO_EVIDENCE.md#probabilistic-bit-estimation), the pulse evidence alone gave one bit a 40.1% probability of being a one. The last verified callsign had a one there. Assuming a 95% chance of repetition raised the model estimate to 92.7%. This changes which bit flips the decoder tries first. The CRC and address checks still apply.

A separate check revealed that enabling repair caused the decoder to miss nine messages it had read cleanly. In [one trace](bench/results/dec09-batch/causes.csv), a second message began 33.667 µs into a 64 µs reply. After repairing the first reply, the decoder resumed searching at about 48 µs, **34 samples too late**.

We extended the overlap search from the last 16 µs to the last 32 µs after a weak-bit repair. The extra interval accepts only full CRC matches. [Replaying all 50 files](bench/coherent/DEC09_BATCH.md#why-bounded-repair-skipped-nine-clean-replies) restored all nine and retained **806,828 of 806,828** clean channel detections. Checking which messages disappeared caught a regression that higher totals alone would have hidden.

### How well did tracking, camera alignment and delivery work?

- **Track prediction.** A [three-mode filter](gateway/src/turn_forecast.mjs) weighs straight flight, a left turn and a right turn as reports arrive. We used it for 966 of [1,350 six-second forecasts](bench/results/kalman-forecast-pilots/turn-default/README.md#accuracy-and-calibration) on November 30 and December 8, falling back to the gateway predictor for the rest. Against later ADS-B fixes, the 95th percentile of horizontal error fell from **90.95 m to 71.22 m**. On December 8, only 18 of 23 cases with larger course changes fell inside the filter’s nominal 95% radius. The dashboard runs a [separate adaptive model](bench/group05/README.md#kalman-forecast-comparison).
- **Camera alignment.** We fitted the camera pose and focal length using three other aircraft. N4174L’s projected path fell within ten pixels of a moving light in [100 of 104 sampled 4K frames](bench/coherent/SKYLINE.md#camera-fit-and-candidate-checks). Shifting the clock by 0.789 s raised the median error from 5.33 to 28.21 pixels. The visual identification remains provisional.
- **Delivery time.** On an M2 laptop, we [replayed two minutes of November 30 IQ](REPRODUCING.md#iq-into-the-live-pipeline) in 1.7 ms blocks. From the last sample of a frame to UDP submission, median latency was **1.09 ms** and the 99th percentile was **1.98 ms**. This interval excludes radio acquisition and browser rendering. [Linux load tests](bench/results/2026-12-20-xeon.md) measured throughput separately.

## Why missed reports matter

A gap in a track can mean that an aircraft sent no broadcast, the receiver missed it, or the software discarded a usable report. Signal recovery can help only when the aircraft transmitted a message.

Two recent U.S. midair collisions illustrate why those distinctions matter.

- **Centennial, Colorado, May 2021.** A Cirrus overshot its approach and collided with a Swearingen on a parallel approach. The [NTSB identified a missed traffic advisory](https://www.ntsb.gov/investigations/Pages/CEN21FA215.aspx) as a contributing factor. Both aircraft appear in the FAA data. In our [offline replay](bench/group05/CENTENNIAL_DATA.md), the model projected each aircraft’s motion using only reports available at each one-second step. It first flagged a potential conflict 27 seconds before the reported collision. That interval measures the behavior of the replay software. We did not measure how a controller or pilot would respond.
- **Washington, D.C., January 2025.** The helicopter involved in the [collision near Reagan National](https://www.ntsb.gov/investigations/Pages/DCA25MA108.aspx) was transmitting Mode S replies but had no ADS-B Out broadcast. Radar still tracked it. The [NTSB concluded that the lack of ADS-B Out did not contribute to the accident](https://www.ntsb.gov/news/Testimony/Pages/Homendy-20260212.aspx). Even a perfect ADS-B decoder could not have recovered a broadcast the helicopter never sent.

The Centennial study starts with published surveillance reports. The Chicago experiments start with radio samples. Neither establishes that this research system could prevent a collision or provide operational flight guidance.

## Conclusions and next experiment

We recovered messages that the baseline receiver missed by combining signals from two antennas and by subtracting stronger transmissions to reveal weaker ones. Checking each message against the original decodes also exposed a regression that a higher total had concealed. We have yet to measure whether the additional reports improve forecasts on the same flights.

For a follow-up, we would freeze the decoder and antenna calibration before a new recording, then compare single-channel, merged and combined results on the same aircraft. A separate reference receiver would let us count corroborated additions, unresolved candidates and lost clean messages. For each track, we would compare the longest gap between positions and six-second forecast error with and without the recovered reports.

## Team contributions

> **Team writing prompt.** Replace the prompts below with your own words before submission. Open with the decision that changed the direction of the project. What evidence led the team from the original [feed design](README_UPDATES.md#earlier-engineering-plan) to signal recovery?

Use the [role notes](TEAM.md#roles) as starting points. Each person should name a choice they made, a result they checked and a limitation they would investigate next. Link the relevant code, test or pull request.

| Contributor | Suggested focus for a short first-person account |
|---|---|
| Aniket | How did you tell when there was enough phase evidence to steer a beam? Show one window you accepted or rejected and how it appears on the map. |
| Daniel | Which delayed or conflicting reports exposed a tracking error? Explain one rule for updating a track and the test that convinced you it worked. |
| Philip | Which receiver comparison changed your interpretation of a recovery? Walk through the evidence for one message and what remains uncertain. |
| Ryan | Which choice in the decoder, replay or feed affected correctness or latency? Give the before-and-after measurement and the cost of the change. |

> **Closing reflection.** Choose one result you would defend in an interview. What did the first version get wrong, who helped catch it, and what would you do differently with another week?

## Get started

The [dashboard](bench/group05/README.md#launch) and [IQ Workbench](bench/iq-gui/README.md) use saved results or generated samples. No radio, private recordings, MATLAB or database are needed for these demos.

On macOS or Linux, install [CMake 3.24+ and a C++20 compiler](SETUP.md#2-install-prerequisites), Python 3.9+, Node.js 22+ with npm, `curl` and `lsof`. From the repository root run `./start.sh`. The first launch fetches the pinned Spring 2025 dashboard and its dependencies and builds the tools. Later launches reuse the staged copy. If the viewer is out of date, [refresh the stage](bench/group05/README.md#launch). Stop the services with `./stop.sh`.

1. **[Replay the helicopter pass](http://127.0.0.1:8001/?demo=helicopters).** The overview shows **62 extra replies**, 20 for N4174L and 42 for N145MC. Follow the [demo script](bench/group05/README.md#helicopter-demo-script) to inspect the recovered position at 173.079 s or [recount all 62](DEMO_EVIDENCE.md#how-the-helicopter-counts-were-checked) with Python 3.
2. **[Simulate a collision](http://127.0.0.1:8765/).** Keep **C++ generator**, choose **Scheduled collisions** and click **Run scenario**. Expect 6 of 9 matches. Switch to **Radio horizon** and run again for 7 of 9. [What changed between the runs](bench/iq-gui/USER_GUIDE.md#first-experiment)

<details>
<summary>Reproduce the 150-aircraft comparison without the dashboard</summary>

Run from the repository root with CMake, a C++20 compiler and Python.

```bash
cmake -S core -B core/build/recovery -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF
cmake --build core/build/recovery --parallel 4 --target adsb-iqsynth adsb-demod adsb-sic
python3 core/bench/recovery_comparison.py core/build/recovery/tools --synthetic
```

In the JSON output, compare `results.legacy.matched` (default, 4,723) with `results.sic.matched` (4,797). Both should have zero `unmatched`. [Configuration and scoring details](core/bench/RECOVERY_COMPARISON.md#what-changed-between-runs)

</details>

## Supporting material and credits

[Setup and tests](SETUP.md) · [Reproduction guide](REPRODUCING.md) · [Engineering notes](REPORT.md) · [Project directory](README_UPDATES.md#16-repository-layout) · [Professor feedback](PROFESSOR_FEEDBACK.md) · [Demo measurements](DEMO_EVIDENCE.md)

Group 09 inherited the [Fall 2025 tracker](FALL2025_README.md) by Saksham Gupta and Apoorv Sagar Pitta. Their [report](PROJECT_REPORT.md), [archived UI](archive/fall-2025/README.md) and [baseline measurements](bench/results/legacy-baseline/README.md) document the earlier system. We adapted the [Spring 2025 Group 05 renderer](bench/group05/README.md#existing-work-reused) for our dashboard. The same credits describe the optional Group 24 database integration. See [NOTICE](NOTICE) and the [Apache License 2.0](LICENSE) for reuse terms.

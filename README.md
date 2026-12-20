# ADS-B Signal Recovery and Aircraft Analytics

IE 421, University of Illinois Urbana-Champaign, **Group 09**. Advised by Prof. David Lariviere.

We use recorded 1090 MHz radio samples to find aircraft messages buried in noise, interference, and overlapping replies. Our main measure is how many **valid transmissions and distinct aircraft** we can recover, with false or unresolved results reported alongside the gains. Sample timestamps support matching, Doppler analysis, receiver alignment, and video correlation. The feed and its latency benchmarks remain available as engineering baselines.

**[Launch the IQ Workbench](bench/iq-gui/USER_GUIDE.md)** to try a nine-message collision experiment in your browser. Generate IQ with C++ or [import a MATLAB recording](bench/iq-gui/USER_GUIDE.md#import-a-recording) and see which transmissions the decoder recovered. Both paths work without a MATLAB installation. The first run needs no radio hardware, recorded data, or database.

## A missing helicopter report over Chicago

In our December 14, 2026 recording, two position reports from helicopter **N4174L** arrived 944 milliseconds apart. We aligned and added the signals from two channels of one Pluto+ radio. At **173.079 seconds**, the decoder found a [position report](bench/matlab/beamforming/dec14-helicopters-rf.jsonl#L464-L468) that neither channel had decoded alone. It split the gap into 518 ms and 426 ms.

Across both helicopters, beamforming recovered **62 additional messages**, bringing the [December 14 replay](bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows) from **745 to 807 distinct broadcasts (+8.3%)**. We counted each broadcast once when the C++ decoder read it on either or both channels. N4174L gained 20 messages and N145MC gained 42.

We used the antenna spacing and orientation estimated from December 9 recordings to steer the beam during gaps in the original analysis. A second decoder in MATLAB reproduced all 62 additions on the combined samples. They included 27 position reports, 28 velocity reports and seven other messages.

**Replay the helicopter pass.** Open the [helicopter map](http://127.0.0.1:8001/?demo=helicopters) to see all 62 extra replies. Under **Inspect a forecast or extra reply**, select **N4174L · 173.079 s · Equal-weight reply**. Use **Next event** to step through recovered messages and forecast comparisons.

## How it fits together

```text
Recorded complex IQ (one or two receivers) ─┐
Synthetic IQ with known truth ──────────────┴─▶ Demodulate ─▶ Mode S frames ─▶ Aircraft tracks
                                             │                 │                  │
                                     A/B sample combining   A/B frame union   replay and map
                                             │                 │                  │
                                      RF and overlap study   cross-checks    skyline alignment
```

[Beast](core/README.md#importing-a-beast-capture) captures enter at the frame stage. They support decoder and track checks, while raw IQ retains the phase, amplitude, and waveform needed for RF studies. [The C++ tools](core/README.md) work offline with recorded or generated data. [MATLAB](bench/matlab/README.md) can generate IQ for a fleet of aircraft or independently check the receiver.

## Measured results

| Experiment | Result and scope |
|---|---|
| Synthetic IQ | readsb recovered 98.8% of clean transmissions at 15–30 dB SNR on the documented 150-aircraft scenario. SigMF truth records timing, signal level, Doppler, and overlaps. [Generator and scenarios](REPRODUCING.md#synthetic-iq-generator) |
| November 30 single-channel IQ | C++ matched 321,722 of 335,768 readsb frames (95.82%), including 76,877 of 78,113 DF17 frames (98.42%). The 39,632 C++-only frames are a separate comparison count. [Capture and match criteria](REPRODUCING.md#november-30-real-iq-results) |
| December 8 paired IQ | The two-channel union contained 164,645 DF17/18 events over 19 min 31 s, 29.7% above the higher-yield channel. Held-out relative timestamp residual was about 97 ns at p99. [Paired replay](REPRODUCING.md#december-8-paired-capture) |
| Aligned offline diversity | Four synthetic scenes rose from 968 to 1,330 truth matches out of 6,910 with zero unmatched outputs. On three real 10 s windows, C++ and MATLAB agreed on 375 additions to the C++ A/B union, 212 of them absent from all individual-channel decodes by either receiver. [Method and controls](REPRODUCING.md#offline-ab-iq-diversity) |
| Transponder frequency | The first calibrated capture had a high-offset tail of 30 among 105 aircraft with at least 100 messages each. A later database join found an operator association on the same capture. Transponder models and the cause of the offset remain unknown. [Carrier study](core/README.md#transponder-frequency-study-readme_updatesmd-225) |

The December 9 skyline pilot produced 115 RF tracks with position fixes from one paired IQ window. Video offset and aircraft identification in the imagery are still provisional. The [Spring 2025 Group 05 dashboard](bench/group05/README.md#launch) is the active aircraft tracker.

For the skyline demo, the professor asked to see **calibrated beamforming, a
geometry-based RF ray trace, and the evidence behind each displayed aircraft**.
The Spring replay shows which channels decoded each reply, the track-steered
additions, and frame-average SNR from the recorded IQ. Across 143 matched
ENY3429 replies the median beam gain over the stronger channel was 1.61 dB.
A fit on 25 aircraft failed to validate absolute bearing on ten held-out aircraft.
The supplied site point supports modeled direct paths to all six beam additions.
The local reflector geometry remains unknown. Carrier statistics for this pass remain open.
[Beamforming replay](bench/group05/README.md#beamforming-replay) · [Demo measurements](REPRODUCING.md#rf-evidence-for-the-skyline-demo)

For other captures, the [offline RF analysis workflow](bench/coherent/RECORDINGS.md)
measures every decoded DF17 aircraft from one or two channels. One recording
report supplies the SNR observations, held-out baseline checks and site paths.

## Get started

Build and test with CMake ≥ 3.24 and a C++20 compiler. Python 3 runs scoring utilities. Node 22 is used for the browser demo. See [Team setup](SETUP.md) for platform details.

```bash
cd core
cmake --preset release
cmake --build --preset release
ctest --preset release
cd ..
```

With the release tools built, run `python3 bench/iq-gui/server.py` from the repository root and open [IQ Workbench](http://127.0.0.1:8765/). For a first run, choose **Scheduled collisions** and select **Run scenario**. The [user guide](bench/iq-gui/USER_GUIDE.md) also covers MATLAB, terrain and the optional Spring 2025 dashboard panel.

To generate, decode and score a 1090 MHz scenario from the command line, run the following.

```bash
mkdir -p core/build/analytics-demo
core/build/release/tools/adsb-iqsynth -o core/build/analytics-demo/scene \
  --aircraft 150 --duration 10 --seed 421 --rate 2400000 --format cu8 --tail 1
core/build/release/tools/adsb-demod core/build/analytics-demo/scene.sigmf-meta \
  --beast core/build/analytics-demo/scene.beast
python3 core/scripts/iq-score.py core/build/analytics-demo/scene.sigmf-meta \
  core/build/analytics-demo/scene.beast
```

For recorded IQ, follow the [readsb comparison](REPRODUCING.md#real-iq-demodulator-comparison) and the [capture receiver notes](SETUP.md#receiver-data). For live or replayed tracks, [launch the Group 05 dashboard](bench/group05/README.md#launch) on port 8001. The [gateway](gateway/README.md#quick-start) supplies the feed and diagnostics on port 8080.

## Project documentation

| Document | What it covers |
|---|---|
| [IQ Workbench user guide](bench/iq-gui/USER_GUIDE.md) | Build, launch, compare generators, interpret results and replay decoded aircraft in Group 05 |
| [C++ and MATLAB IQ generators](bench/iq-gui/GENERATOR_COMPARISON.md) | Choose a generator, reproduce the fixed schedules and understand why identical seeds yield different traffic and recovery rates |
| [Analytics checks](SETUP.md#analytics-checks) | Reproduce the automated Workbench, Group 05, coherent IQ, forecast and MATLAB checks |
| [Offline forecast studies](core/bench/KALMAN_ROUND2.md), [preamble study](core/bench/PREAMBLE_BIT_CONFIDENCE.md), [collision recovery](bench/matlab/README.md#optional-rf-experiments) | Experimental results, controls and reproduction steps |
| [Current project plan](README_UPDATES.md) | Analytics priorities, deliverables, and the earlier pipeline design |
| [Professor feedback and research tracker](PROFESSOR_FEEDBACK.md) | Supervisor requests, the three reference screenshots, supporting results, and open questions |
| [Reproducing the results](REPRODUCING.md) | Synthetic scenarios, capture controls, decoder comparisons, alignment, and benchmarks |
| [Team roles and workflow](TEAM.md) | Ownership, review, and squash merges |
| [Project report](REPORT.md) | Analytics findings, limitations, and supporting engineering measurements |
| [Core](core/README.md), [MATLAB](bench/matlab/README.md), [decoder cross-check](bench/crosscheck/README.md) | Generation, demodulation, calibration, tracking, and independent comparisons |
| [Group 05 dashboard](bench/group05/README.md), [gateway](gateway/README.md), [protocol](protocol/feed_spec.md), [verification models](spec/README.md) | Track display and feed infrastructure |

## History and reuse

The repository retains its original `IE421-G19-ADSB` name. **Group 19** is the previous Fall 2025 team, whose [archived UI](archive/fall-2025/README.md), [README](FALL2025_README.md), [report](PROJECT_REPORT.md), and [benchmark baseline](bench/results/legacy-baseline/README.md) document the inherited system. For provenance and licensing see [NOTICE](NOTICE) and [Apache License 2.0](LICENSE).

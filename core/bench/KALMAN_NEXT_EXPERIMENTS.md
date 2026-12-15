# Kalman filters for maneuver detection and weak-reply recovery

December 15, 2026 · IE 421 · Offline research

**Test a filter that can change the direction of a forecast during a turn. For carrier frequency, keep a running mean as the benchmark to beat.** The first recommendation follows a four-clip position replay and published ADS-B tracking experiments. The second follows a three-clip carrier test in which a running mean beat the tested Kalman filter every time. Prof. Lariviere asked for actual maneuver detection, frequency predictions from receiver-relative motion and jitter, and one change per receiver experiment. [Professor’s directions](../../PROFESSOR_FEEDBACK.md#1-weak-signal-recovery) · [Yang, Sun & Rajan, ADS-B trajectory experiments](https://repository.tudelft.nl/record/uuid%3A00547734-93e1-4eca-af9d-3d126fa5bb22) · [Position replay](#1-what-does-the-current-maneuver-option-change) · [Carrier replay](#2-how-predictable-is-the-next-carrier-measurement)

The [follow-up test results](KALMAN_PILOT_RESULTS.md) cover labeled turn transitions, causal Doppler on the full November 30 recording, and a fresh exact-payload repair benchmark.

## 1. What does the current maneuver option change?

**Measured.** I replayed four consecutive December 9 RX1 clips with weak-bit repair disabled. Each supplied three complete 32-second windows. The study observes 20 seconds, withholds subsequent messages, and scores predictions against withheld, globally decoded airborne positions. Both models ingest the same clean positions and Type Code 19 (TC19) ground velocities. The maneuver option uses recent acceleration to widen the forecast region while retaining the constant-velocity point estimate. The browser and gateway have a separate display predictor. [Replay implementation](position_prior_study.cpp) · [Position filter](../include/adsb/demod/kalman_position_prior.hpp) · [Capture and decoder settings](POSITION_PRIOR.md#december-9-early-paired-validation) · [Gateway predictor](../../gateway/README.md#probability-cones-and-collisions)

| RX1 clip start (capture clock) | Available / queried at 3–6 s | 95th-percentile horizontal error, both models | Coverage of nominal 95% region, fixed → maneuver | Median radius, fixed → maneuver |
| --- | ---: | ---: | ---: | ---: |
| 08:22:14.997 | 272 / 290 | 24.55 m | 100.00% → 100.00% | 51.89 → 53.98 m |
| 08:23:59.164 | 329 / 340 | 44.81 m | 95.44% → 99.39% | 53.50 → 56.07 m |
| 08:25:43.331 | 351 / 366 | 69.40 m | 94.87% → 98.86% | 52.05 → 54.45 m |
| 08:27:27.497 | 317 / 322 | 46.58 m | 95.58% → 100.00% | 50.32 → 52.76 m |

The clearest counterexample to widening every region is the first clip. The fixed model already contained all 272 available reference positions. At 0–1 s, both variants also produced identical 95% coverage within each clip, ranging from 88.99% to 95.50%. These are within-session comparisons to aircraft broadcasts. Each aircraft can contribute multiple forecasts and the clips lack independent physical position or maneuver-onset labels. [Replay commands and input fingerprints](#reproduce-the-measurements) · [Olive et al., ADS-B measurement noise and quantization](https://journals.open.tudelft.nl/joas/article/view/7882)

**Next experiment.** Compare the frozen constant-velocity filter against an interacting multiple-model filter (IMM) with straight and coordinated-turn motion. An IMM mixes the previous model states and updates each model’s probability from how well it predicts the new observation. That lets the turn model move the forecast center along a curve. Yang et al. observed the sharp-turn limitation of a standard Kalman filter on two ADS-B datasets. Their results motivate testing a switching model here. They evaluated trajectory error, which leaves the effect on packet recovery open. [Blom & Bar-Shalom, original IMM algorithm](https://doi.org/10.1109/9.1299) · [IMM mixing and measurement likelihood, equations 5–17](https://www.mdpi.com/1424-8220/25/8/2531) · [Yang et al.](https://repository.tudelft.nl/record/uuid%3A00547734-93e1-4eca-af9d-3d126fa5bb22)

1. Start with straight → turn → straight truth tracks, both turn directions, and straight-only controls. Include a turn rate between the model’s nominal rates. The existing synthetic study sets turn rate at aircraft creation, so it can test sustained turns but cannot label a switch that occurs mid-track. Feed both models identical clean observations at the same times, preserve the current ten-second expiry, and move the outage across the onset, middle and exit of the turn. [Synthetic motion](../src/sim/synth.cpp) · [Study and expiry](POSITION_PRIOR.md#run-the-predictor-comparison)
2. Choose the transition probabilities and maneuver declaration rule on development tracks. Freeze them before testing on disjoint aircraft and sessions. Score onset delay, missed turns and false declarations per straight-flight hour. At each outage age report forecast availability, p95 error, coverage and region size. Advance the turn model only if it lowers turn error at comparable availability and meets a prespecified straight-flight error budget. For a later climb test, use source-compatible altitude and vertical rate. TC19 distinguishes barometric and GNSS vertical rate, and selected altitude or heading is evidence of intent. [Professor’s maneuver guidance](../../PROFESSOR_FEEDBACK.md#4-maneuvers-and-external-flight-data) · [TC19 fields](https://mode-s.org/1090mhz/content/ads-b/5-airborne-velocity.html) · [Project holdout rules](RF_FUSION_REQUIREMENTS.md#4-fusion-and-evaluation-rules-shared-across-capabilities)

## 2. How predictable is the next carrier measurement?

**Measured.** On three ten-second slices of December 8 RX1, I used the known address of each clean DF17 reply to predict its receiver-relative carrier frequency from earlier replies with that address. This evaluates an established track on successfully decoded bursts. Both the history and scoring set require zero clipped pulse samples, coherence ≥0.9 and estimated frequency standard error ≤300 Hz. Each prediction uses at least five previous qualifying measurements and resets after a gap over three seconds. All methods score the same bursts. [December 8 capture](../../REPRODUCING.md#december-8-paired-capture) · [Carrier estimator and quality fields](../include/adsb/demod/carrier.hpp) · [Project quality cuts](../scripts/carrier-study.py) · [Scorer](score_carrier_forecasts.py)

| RX1 clip offset | Aircraft scored | Forecasts | Last burst | Median of last 5 | Running mean | Scalar Kalman | Kalman 95% interval coverage |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 s | 45 | 823 | 304.7 Hz | 247.0 Hz | **233.5 Hz** | 237.4 Hz | 99.6% |
| 580 s | 33 | 604 | 360.8 Hz | 314.8 Hz | **285.2 Hz** | 292.7 Hz | 99.0% |
| 1160 s | 34 | 636 | 343.4 Hz | 289.3 Hz | **256.2 Hz** | 262.5 Hz | 100.0% |

The four error columns give the 95th percentile of absolute next-measurement error. The Kalman filter beat the last burst and five-burst median. Adding the full-history running mean as a control reversed that apparent advantage in every clip. The nominal 95% measurement intervals also overcovered in all three clips. These 2,063 forecasts cover 30 seconds from one receiver session and use the next burst’s fitted carrier as reference. They establish neither absolute transmitter frequency nor weak-frame yield. [Scorer and estimators](score_carrier_forecasts.py) · [Reproduction](#reproduce-the-measurements)

The pilot assumes a random walk in observed frequency with process variance growth of 10,000 Hz²/s and measurement standard deviation of 300 Hz. Those are experimental settings. It scores the forecast before the update and includes measurement variance in the next-observation interval. The per-burst standard error is used only for the quality cut. No receiver position or oscillator correction enters this comparison. [Scalar Kalman predict/update equations](https://kalmanfilter.net/kalman1d.html) · [Exact settings](score_carrier_forecasts.py)

**Next experiment.** Give the running mean and the Kalman model the same Doppler correction on a longer session with receiver geometry. With range rate positive for recession, use the one-way term −f₀ × range-rate / c. Estimate the residual carrier offset from earlier clean bursts. Predict the next observed frequency by adding Doppler computed from the track *before* the query. The carrier tool ingests the frame before exporting track-derived Doppler, so using that row’s Doppler directly could let the answer influence the prediction. Start with the geometric correction alone. Add offset drift as a second state only in a separate comparison. Use a stationary or calibrated source to check receiver drift, and report residual jitter, error and interval coverage by gap, signal strength and session. This tests the professor’s frequency idea while retaining the full receiver passband. [One-way Doppler](https://www.mathworks.com/help/phased/ug/doppler-shift-and-pulse-doppler-processing.html) · [Carrier export order](../tools/adsb_carrier.cpp) · [Receiver calibration and drift](../scripts/carrier-study.py) · [Professor’s frequency observations](../../PROFESSOR_FEEDBACK.md#3-multi-aircraft-signal-generator-and-frequency-study)

## 3. Does either forecast recover more correct replies?

**Proposed decision test.** Keep the better-performing forecast offline until it earns its place in the decoder. Prior project replays recorded 219 exact companion matches among 896 additional outputs, leaving 677 unresolved. That is partial corroboration. The trace also lacks a count of all eligible attempts, including attempts that emit nothing, so it cannot establish the wrong-repair rate per attempt. Ren, Wang and Zhang provide a published RF-confidence baseline for bounded ADS-B bit correction. Their study does not evaluate this project’s Kalman prior. [Project repair evidence and limits](POSITION_PRIOR.md#maintainer-handoff) · [Ren et al., matched-filter bit confidence](https://www.sciencedirect.com/science/article/abs/pii/S1874490719300795)

Replay identical IQ with the frozen receiver, then run a comparison that changes only the motion likelihood. In a separate comparison change only the carrier residual. Keep the one/two-bit candidate budget, CRC checks and clean-only state updates fixed. Score known synthetic payloads first, including silence, unrelated aircraft and overlaps. Then replay a fresh paired session and compare exact payload **and** arrival time against repair-disabled companion decodes. Include readsb on the same IQ under the professor’s capture settings. Report eligible attempts, exact gains, correct baseline losses, wrong addresses, wrong positions, unresolved outputs, distinct aircraft and processing cost. Set the false-repair budget before examining the fresh session. A lower forecast error justifies this test. Use the exact-payload comparison to establish recovery gain. [Professor’s evaluation guidance](../../PROFESSOR_FEEDBACK.md#1-weak-signal-recovery) · [Paired scoring and data separation](POSITION_PRIOR.md#data-separation) · [readsb comparison procedure](../../REPRODUCING.md#real-iq-demodulator-comparison)

## Reproduce the measurements

Run from the repository root with the existing local capture slices. The measurements use the working tree based on `1ade3f7`. The position study and filter header SHA-256 prefixes are `8fb5ac3ac2ce` and `559e67766221`. The carrier source prefix before disabling weak-bit repair is `203ad6fd208e`. The temporary carrier executable uses a copy with weak-bit repair explicitly disabled and single-bit correction at its default of off. [Carrier configuration](../include/adsb/demod/demod.hpp) · [Carrier entry point](../tools/adsb_carrier.cpp) · [Position study](position_prior_study.cpp)

```sh
work=$(mktemp -d)
cmake -S core -B "$work/build" -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF -DADSB_BUILD_BENCH=OFF
cmake --build "$work/build" --target adsb_core
c++ -std=c++20 -O2 -ffp-contract=off -Icore/include core/bench/position_prior_study.cpp \
  "$work/build/libadsb_core.a" -o "$work/position-study"
for clip in core/build/kalman-dec09-early-pairs/*/rx1-clean.beast; do
  shasum -a 256 "$clip"
  "$work/position-study" --beast "$clip"
done

sed 's/adsb::demod::DemodConfig dcfg;/adsb::demod::DemodConfig dcfg; dcfg.weak_bits = 0;/' \
  core/tools/adsb_carrier.cpp > "$work/clean_carrier.cpp"
c++ -std=c++20 -O2 -ffp-contract=off -Icore/include "$work/clean_carrier.cpp" \
  "$work/build/libadsb_core.a" -o "$work/clean-carrier"
for part in start middle end; do
  clip="core/build/ab-capture-20261208/rx1-${part}.sc16q11"
  shasum -a 256 "$clip"
  "$work/clean-carrier" "$clip" --format sc16q11 --rate 2400000 --out "$work/$part.csv"
done
python3 core/bench/score_carrier_forecasts.py "$work/start.csv" "$work/middle.csv" "$work/end.csv"
```

Input SHA-256 prefixes, in table order, are `3dd756401593`, `69b3e0e7f226`, `f861148f88d3`, `021c3b69374b` for the December 9 clean Beast files and `e6ebe7794321`, `0341f6fd431c`, `dc83501ac863` for the December 8 raw IQ clips. The December 9 archive hash and extraction settings are in the original study. The December 8 slices come from the RX1 archive member at 2.4 million complex samples/s, four bytes per sample, with ten seconds per slice. [December 9 archive identity](POSITION_PRIOR.md#december-9-early-paired-validation) · Local archive manifest at `core/build/ab-capture-20261208/archive-manifest.json`

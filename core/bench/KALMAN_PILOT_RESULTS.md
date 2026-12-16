# Testing maneuver and carrier forecasts

December 15, 2026 · IE 421 · Offline studies

The [second round of tests](KALMAN_ROUND2.md) covers lower turn-entry probabilities, real outage forecasts, carrier memory length and a fixed-width repair comparison.

## 1. Can the filter detect a turn early enough to improve the forecast?

**Decision. Keep the turn model offline.** Before running the experiment, we required a lower six-second p95 position error during sustained turns in both directions, with a maximum 10% increase on straight controls. The interacting multiple-model filter (IMM) improved mid-turn forecasts at every tested turn rate. Straight-control p95 error rose 11.4–15.1% across the four cutoff times. The pilot missed its acceptance criterion. [All forecast rows and detection counts](../../bench/results/kalman-forecast-pilots/maneuvers.txt) · [Study design and literature](KALMAN_NEXT_EXPERIMENTS.md#1-what-does-the-current-maneuver-option-change)

| Six-second forecast | Constant velocity, p95 | Straight/turn IMM, p95 |
| --- | ---: | ---: |
| Straight control at the mid-turn test time | 23.38 m | 26.04 m |
| Sustained −2°/s turn | 171.45 m | 53.59 m |
| Sustained +2°/s turn | 178.88 m | 50.90 m |
| Turn begins two seconds into outage, +2°/s | 70.83 m | 70.98 m |
| Turn ends two seconds into outage, +2°/s | 117.48 m | 47.33 m |
| Outage starts four seconds after the +2°/s turn ends | 25.17 m | 39.30 m |

**Detection and uncertainty.** The IMM declared the correct direction in 254/256 turns at ±2°/s, 256/256 at ±3°/s, and only 4/256 at ±1°/s. At ±2°/s, median onset delay was 4 s for positive and 5 s for negative turns among detected cases. Straight-only controls produced zero false declarations in 1.78 scored aircraft-hours. At the mid-turn cutoff, the six-second nominal 95% ellipse covered all 128 trials in each rate group under the IMM. On straight controls its median equal-area radius grew from 74.57 to 88.30 m. The complete output includes every cutoff at 1, 3, 6, 10 and 12 seconds. Both filters supplied all 128 forecasts per cell through ten seconds and expired at twelve. [Scored rows](../../bench/results/kalman-forecast-pilots/maneuvers.txt)

**What was tested.** We used a Python implementation of the project’s horizontal constant-velocity equations as the control. The challenger uses the same state, measurement noise and process noise, with model rates of 0 and ±2°/s. Both see alternating position and ground-velocity observations on half-second ticks. The trajectories use analytical circular arcs with known onset at 20 s and exit at 40 s, straight controls, random initial directions and speeds, and independent Gaussian measurement errors. A turn declaration requires two consecutive updates with the same turn mode at probability ≥0.8. Forecasts branch from the last observation and receive no further updates during the simulated outage. The development seed was 42101. The table uses separate seed 42102, with 128 trials for each of seven rates. These trials test motion estimation on noisy metric coordinates. They do not exercise CPR decoding, intermittent updates or independently observed real maneuvers. A focused next experiment would change only the probability of leaving straight flight, then repeat the frozen test on fresh seeds, including the gentle-turn controls. [Simulator, settings and scoring](maneuver_forecast_study.py) · [Receiver control equations](../include/adsb/demod/kalman_position_prior.hpp) · [Numerical controls](test_forecast_studies.py)

## 2. Does past receiver-relative motion improve the next carrier forecast?

**Decision. Retain the raw-frequency Kalman filter and the Doppler-corrected mean as comparators for the next recording.** On November 30 RX2, adding Doppler lowered the running mean’s p95 error by 51.14 Hz. It changed Kalman p95 by 0.02 Hz. The raw Kalman filter performed better than the running mean on this longer recording. The earlier three ten-second December 8 RX1 clips favored the mean. Duration, aircraft mix, session and receiver differed, so this comparison cannot identify which difference accounts for the reversal. [Full carrier results](../../bench/results/kalman-forecast-pilots/carrier.txt) · [December 8 pilot](KALMAN_NEXT_EXPERIMENTS.md#2-how-predictable-is-the-next-carrier-measurement)

| Next-burst metric | Running mean | Mean + Doppler | Scalar Kalman | Kalman + Doppler |
| --- | ---: | ---: | ---: | ---: |
| p95 absolute error, all 58,787 forecasts | 389.87 Hz | 338.73 Hz | 296.73 Hz | 296.71 Hz |
| p95 error, 11,647 updates at least 0.5 s apart | 357.96 Hz | 325.84 Hz | 304.74 Hz | 305.38 Hz |
| Median of 117 per-aircraft p95 errors | 296.53 Hz | 280.85 Hz | 273.54 Hz | 275.34 Hz |

**How the comparison stays causal.** All four estimators use identical bursts and resets. For each query, the scorer takes the last available earlier DF17 track-derived range rate and holds it constant to the query time. The previous geometry report must be at most 3 s old and its underlying position at most 10 s old. The scorer applies one-way Doppler to the nominal carrier. It saves the current row’s track geometry only for future predictions. The corrected estimators learn the residual after removing that burst’s pre-query correction. We retained the December 8 quality cuts and scalar noise settings. Of 74,408 qualifying DF17 bursts, 63,255 had eligible prior geometry and 58,787 had the five earlier observations required for scoring. Positions are aircraft-reported, radial velocity comes from the recorded track, and the frequency reference is a fitted burst observed by one receiver. [Scorer](score_doppler_forecasts.py) · [Lagged-geometry control](test_forecast_studies.py) · [Carrier geometry implementation](../tools/adsb_carrier.cpp) · [Source capture and receiver coordinates](../../REPRODUCING.md#transponder-carrier-frequency-study-method)

Doppler correction improved within-aircraft p95 for 78/117 aircraft with the running mean and 60/117 with the Kalman filter. The nominal Kalman 95% next-measurement interval covered 99.84% of raw and 99.85% of corrected observations. These filtered, already-decoded bursts support a frequency forecasting comparison. Detecting additional weak replies requires testing the prior against the same IQ with known or corroborated payloads. [Per-aircraft and interval results](../../bench/results/kalman-forecast-pilots/carrier.txt) · [Professor’s weak-signal criteria](../../PROFESSOR_FEEDBACK.md#1-weak-signal-recovery)

## 3. What does the existing Kalman repair gate contribute on known payloads?

**Decision. Keep the existing receiver as the control.** We rebuilt the experimental repair study from revision `5ff6057c423a0b9673edbcee65fd26eae1b915df` and used a fresh synthetic seed, 42103. Across the same 598 airborne position transmissions missed by ordinary decoding, the legacy search recovered 44. Adding only the Kalman innovation veto at threshold 10 still recovered 44. Tightening it to 2 reduced recoveries to 41 and lost three legacy exact payloads. The wider legacy-first fallback recovered 49 and preserved every legacy exact payload. That last comparison also expands the bit search, so the five extra recoveries cannot be attributed to the Kalman veto alone. [Raw results](../../bench/results/kalman-forecast-pilots/repair.csv) · [Exact-payload matcher and configurations](kalman_repair_study.cpp)

The simulator deliberately weakened 323 known bursts. Legacy delivered 179 of them and the fallback delivered 180. Every configuration had 26 unmatched outputs overall and zero unmatched outputs attributed to extended position repair. These counts describe one synthetic seed. The runner used the existing position gate throughout. The new maneuver and carrier forecasts have no measured effect on weak-packet recovery in this study. [Per-method counts](../../bench/results/kalman-forecast-pilots/repair.csv) · [Field evaluation requirements](POSITION_PRIOR.md#data-separation)

## Reproduce

The position and carrier experiments use the working tree based on `1ade3f7`, Python 3.13.2 and NumPy 2.2.4. For the carrier test, first build the temporary repair-disabled `clean-carrier` executable using the earlier research note and retain its `work` directory variable in the shell. The full November 30 CSV had SHA-256 `8273ddd12a902cf0cc92f1bbe842784f6dc5ef688d24f90174d0f1b471343e92`. [Clean-carrier build commands](KALMAN_NEXT_EXPERIMENTS.md#reproduce-the-measurements) · [IQ format and capture hash](../../REPRODUCING.md#november-30-real-iq-results)

```sh
python3 -m unittest discover -s core/bench -p test_forecast_studies.py
python3 core/bench/maneuver_forecast_study.py --seed 42101 --per-rate 16
python3 core/bench/maneuver_forecast_study.py --seed 42102 --per-rate 128
"$work/clean-carrier" rx2_20261130_192146.sc16 --format sc16q11 --rate 2400000 \
  --center 1090000000 --receiver 41.8825,-87.6441,180 --out "$work/nov30.csv"
python3 core/bench/score_doppler_forecasts.py "$work/nov30.csv"
```

To repeat the separate repair benchmark on macOS, build it from the pinned experimental revision. This supplies the decoder and scorer used for the exact-payload results. [Repair source](kalman_repair_study.cpp) · [Experimental receiver study](POSITION_PRIOR.md#maintainer-handoff)

```sh
repair_dir=$(mktemp -d)
git archive 5ff6057c423a0b9673edbcee65fd26eae1b915df core | tar -x -C "$repair_dir"
(
  cd "$repair_dir" || exit 1
  cmake -S core -B build -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF -DADSB_BUILD_BENCH=OFF
  cmake --build build --target adsb_core
  c++ -std=c++20 -O2 -ffp-contract=off -Icore/include core/bench/kalman_repair_study.cpp \
    build/libadsb_core.a -o repair-study
  ./repair-study 42103 --degrade
)
```

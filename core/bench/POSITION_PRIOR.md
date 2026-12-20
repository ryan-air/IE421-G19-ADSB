# Kalman filter and experimental airborne DF17 repair gate

The [forecast study](KALMAN_NEXT_EXPERIMENTS.md), [first pilot](KALMAN_PILOT_RESULTS.md)
and [second pilot](KALMAN_ROUND2.md) compare motion and carrier forecasts offline.
The [preamble and bit-confidence study](PREAMBLE_BIT_CONFIDENCE.md) examines
where valid packets drop out before repair.

PR #55 uses RF bit likelihoods, a callsign prior, and a separate position
prior for expanded DF17 repair. Its position prior anchors on clean even/odd
CPR and estimates velocity from successive fixes. The outage study compares
that predictor with two offline Kalman estimates and evaluates two forecast
covariance models for the estimate that uses TC19. The end-to-end goal is more
correct frame recoveries on new recordings, with false repairs measured
alongside them.

## Maintainer handoff

PR #56 is ready for review as an opt-in offline experiment. The CRC-only
overlap scan applies to the existing receiver path by default. The wider
Kalman search can be exercised with `--kalman-repair-fallback
--kalman-repair-pool 24 --kalman-repair-nis-max 10`. Keep these settings
frozen for the next independent-session evaluation.

| Area | Current status |
| --- | --- |
| Causal prediction | Implemented in [`KalmanPositionPrior`](../include/adsb/demod/kalman_position_prior.hpp). It uses elapsed receiver sample time, CRC-clean CPR positions, and optional clean TC19 ground velocity. |
| Forecast uncertainty | The outage study compares position-only and TC19 filters plus a maneuver-aware covariance variant. Short gaps still show undercoverage in multiple captures. |
| Candidate scoring | The demodulator can apply a fixed-CV Kalman innovation veto to the existing bounded position repair. Same-ICAO checks and a clean local CPR reference constrain the candidate. The feature is opt-in for offline decoding. |
| Evidence and validation | In paired field replays, 219 of 896 additional outputs have exact companion matches and 677 remain unverified. The latest four windows corroborated 51 of 235 additions and preserved baseline output. Known-payload overlap tests in the same batch recovered 18 more exact payloads than legacy and observed zero wrong fallback payloads at the tested starts. |
| Default promotion | Prespecify a field false-repair budget, freeze the decoder, and evaluate independently labeled natural outputs from fresh sessions. Inspect verification coverage by RF and overlap condition and require zero correct baseline losses. Event logging for eligible attempts with no emission is needed to measure the per-attempt rate. |

## Run the predictor comparison

```sh
cmake -S core -B core/build/bench -DADSB_BUILD_BENCH=ON -DADSB_WERROR=ON
cmake --build core/build/bench --target adsb-position-prior-study
core/build/bench/bench/adsb-position-prior-study
```

The study feeds clean encoded DF17 transmissions to the production
`PositionPrior` for the first 20 seconds. Its accepted CPR fixes go to both
Kalman variants. One variant also receives clean TC19 subtype 1/2 ground
velocity. This shares CPR decoding and the existing plausibility checks so the
comparison measures the predictor. The study simulates a receiver outage for
the remaining 12 seconds and queries each predictor at every withheld position
transmission. Only the scorer sees geographic truth. Each scenario has 48
airborne aircraft. `mixed-sparse` uses a 50% turning population and drops 65%
of the clean input frames in expectation before the outage.

The CSV includes forecast availability and horizontal p50/p95 error. For the
Kalman rows it also shows empirical coverage inside nominal 50%, 90%, and 95%
regions, median nominal 95% radius, mean horizontal normalized estimation error
squared (NEES), and mean Gaussian negative log-likelihood (NLL). These columns
are conditional on an available forecast. A calibrated 2D Gaussian would have
mean NEES near 2. Lower NLL rewards a distribution that assigns more density to
the observed positions and penalizes excessive widening.

### Initial synthetic results

| Scenario | Outage age | Baseline p95 | Position KF p95 | Position + TC19 KF p95 | Position + TC19 95% coverage |
| --- | --- | ---: | ---: | ---: | ---: |
| Straight | 1–3 s | 24.79 m | 3.09 m | 2.76 m | 100.00% |
| Turning | 1–3 s | 53.01 m | 124.01 m | 46.38 m | 63.54% |
| Turning | 3–6 s | 176.56 m | 293.98 m | 166.69 m | 40.61% |
| Mixed, sparse | 1–3 s | 104.02 m | 184.35 m | 80.93 m | 80.53% |
| Mixed, sparse | 3–6 s | 169.13 m | 270.75 m | 166.60 m | 63.57% |

All three predictors had identical availability in these runs. The starting
parameters are 12 m position standard deviation, 1.5 m/s ground-velocity
standard deviation, 100 m/s initial velocity standard deviation, and 9 m²/s³
white-acceleration spectral density, each per axis. The coverage shows substantial
underestimation of turning uncertainty. Treat the parameters as provisional
until replay-based calibration. Use a separate held-out set to evaluate them.

An exploratory sweep on seeds 731–733 raised process noise from 9 to 36 m²/s³.
For the TC19 variant at 3–6 s, turning coverage rose from 46.32% to 82.46%, and
turning p95 error fell from 151.16 m to 145.19 m. At 144 m²/s³, coverage reached
100% in all three scenarios for this bin. The sweep checked sensitivity and left
the study defaults in place. Replay should evaluate both coverage and region
size, especially when a single setting is used for straight and turning flight.

### Baseline reference

| Time since outage began | Straight p95 | Turning p95 | Forecasts, straight / turning |
| --- | ---: | ---: | ---: |
| 0–1 s | 10.47 m | 13.66 m | 102/102 · 93/93 |
| 1–3 s | 24.79 m | 53.01 m | 191/191 · 192/192 |
| 3–6 s | 46.98 m | 176.56 m | 285/285 · 293/293 |
| 6–10 s | 74.19 m | 452.34 m | 359/383 · 364/387 |
| 10–12 s | — | — | 0/191 · 0/190 |

The prior expires ten seconds after its last clean fix. Some tracks expire
before ten seconds of outage because their last fix precedes the cutoff.
These deliberately clean synthetic inputs isolate model error during
forecasting. Extend the scenarios with abrupt maneuver transitions, ambiguous
or inconsistent CPR, and real RF.

## Replay recorded frames

Pass a continuous Beast capture with a 12 MHz receiver clock. Generate the
capture with the decoder's repair options disabled. Beast carries decoded
payloads and provides no marker indicating that a frame was repaired upstream.

```sh
core/build/release/tools/adsb-demod CAPTURE.sigmf-meta --weak-bits 0 --beast clean.beast
core/build/bench/bench/adsb-position-prior-study --beast clean.beast
```

The replay uses non-overlapping 32 s windows with the same 20 s observation
period and 12 s simulated outage. The scorer labels a withheld position from
its CPR frame and an earlier opposite-parity frame for the same aircraft within
1.5 s. During the outage, those frames are available only to the scorer. This
measures agreement with withheld broadcast positions from one receiver.

The November 30 archive `core/build/real-iq-validation/rx2-no-weak-bits.beast`
provided 25 complete windows. All predictors had identical availability.

| Outage age | Forecasts / queries | Baseline p95 | Position KF p95 | Position + TC19 KF p95 | Position + TC19 95% coverage |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0–1 s | 482 / 493 | 39.18 m | 18.55 m | 16.47 m | 87.76% |
| 1–3 s | 965 / 997 | 72.65 m | 35.97 m | 25.33 m | 93.26% |
| 3–6 s | 1381 / 1456 | 148.35 m | 79.03 m | 52.12 m | 94.64% |
| 6–10 s | 1505 / 1928 | 243.17 m | 173.98 m | 133.13 m | 92.96% |
| 10–12 s | 0 / 908 | — | — | — | — |

### November 19 Beast archive

The workspace archive `20261119093600_beast_binary.tar.bz2` contains a gzip
tar stream with one 3,151,103,858-byte Beast member. Four 16 MiB slices
starting at uncompressed offsets 0, 1,073,741,824, 2,147,483,648, and
3,134,326,642 supplied 244 complete replay windows and 63,513 scored position
forecasts. Each slice starts a fresh timeline. These are temporal checks from
one archive, with upstream repair settings and receiver provenance unknown.

| Simulated outage age | Forecasts | Legacy p95 range | TC19 Kalman p95 range | TC19 forecast 95% coverage range |
| --- | ---: | ---: | ---: | ---: |
| 0–1 s | 6,758 | 31.60–39.54 m | 13.89–16.25 m | 88.31–92.86% |
| 3–6 s | 19,997 | 130.01–176.05 m | 31.67–58.62 m | 94.63–98.25% |

Use `adsb-position-prior-study --beast CLIP.beast --innovations` to export
the held-out broadcast's local CPR residual, forecast and candidate variances,
score, and disagreement from a causal global CPR reference. The replay uses
the same fixed TC19 filter and local-candidate scoring as the experimental
repair gate. Forecast coverage above uses the forecast variance alone.

With the additional provisional 12 m candidate standard deviation, the
empirical 95th percentile of the 0–1 s innovation score varied from 1.05 to
1.48 across the four slices. The usual diagnostic cutoff of 5.99 covered
99.31–99.76% of the broadcasts in this bin. A cutoff of 1.05 fitted to the
first slice covered only 92.15–93.32% in the three later slices. At 3–6 s, the
first-slice cutoff yielded 94.01–97.52% coverage in later slices. These results
measure agreement with observed broadcasts and leave the RF-conditioned
acceptance threshold to raw IQ replay with labeled repairs.

## Maneuver-aware forecast uncertainty

`kalman-tc19-maneuver` uses the same constant-velocity position estimate as
`kalman-position-tc19`. It adds an outage covariance term for acceleration that
might persist during the forecast. Estimate horizontal acceleration from recent
clean TC19 velocity differences, smoothed with a one-second time constant.
Use intervals of 0.25 to 3 seconds and cap the acceleration magnitude at
15 m/s². A new filter update more than 3 seconds after the velocity reference
falls back to the base covariance until the reference is refreshed.

For forecast time `dt` from the last filter update, add `a² * dt⁴ / 8` to each
horizontal position variance, where `a` is the bounded acceleration magnitude.
This gives each axis half the acceleration power and projects it into position
with `dt² / 2`. The result is a circular region that widens when the aircraft has
recently maneuvered. Both variants produce the same mean forecast and availability.

| Dataset | Outage age | Forecasts | Nominal 95% coverage, base → maneuver | Median radius, base → maneuver |
| --- | --- | ---: | ---: | ---: |
| Synthetic straight | 3–6 s | 285 | 100.0% → 100.0% | 47.3 → 47.3 m |
| Synthetic turning | 3–6 s | 293 | 40.6% → 100.0% | 47.4 → 99.0 m |
| Synthetic mixed and sparse | 3–6 s | 280 | 63.6% → 89.3% | 62.7 → 75.0 m |
| November 30 development | 3–6 s | 1381 | 94.6% → 98.4% | 52.5 → 55.0 m |
| December 9 holdout | 0–1 s | 95 | 87.4% → 87.4% | 11.3 → 11.3 m |
| December 9 holdout | 1–3 s | 188 | 88.3% → 91.0% | 19.8 → 20.2 m |
| December 9 holdout | 3–6 s | 253 | 94.9% → 97.2% | 50.3 → 52.5 m |
| December 9 holdout | 6–10 s | 319 | 96.6% → 99.7% | 105.9 → 111.0 m |

The holdout is the December 9 skyline Rx1 export at
`core/build/box-skyline-pilot/rx1.beast`, generated with `--weak-bits 0`. It
provides three complete windows. At 3–6 s, mean NLL fell from 8.46 to 8.31 on
this holdout and from 15.71 to 10.26 in the synthetic turning scenario.
Long turns can still over-widen the region. The subsecond replay undercoverage remains
an open calibration issue, and the replay references are reported CPR locations.
The maneuver covariance is an offline comparison option while the receiver
repair gate awaits validation on exact payload recovery.

## Filter model and receiver integration

- The offline filter maintains east and north position and velocity in meters
  and meters per second around a clean CPR anchor. It uses elapsed sample time
  in both the state transition and process covariance. The constant-velocity
  model uses continuous white acceleration. Per axis, with spectral density `q` and
  elapsed seconds `dt`, integrate the outer product of `[t, 1]` over the
  interval to get `Q = q * [[dt^3/3, dt^2/2], [dt^2/2, dt]]`.
- Both variants initialize from a clean globally paired CPR fix with broad
  velocity uncertainty. The position-plus-velocity variant uses clean DF17
  TC19 ground speed and track (subtypes 1/2). The recovery score operates on
  horizontal position. Fit measurement uncertainty from clean position and
  velocity residuals on development captures. CPR quantization, shared CPR references, and
  receiver conditions can make errors correlated.
- The receiver's experimental gate compares CRC-valid extended candidates to
  the fixed CV Kalman forecast. The receiver associates an extended candidate
  with the original ICAO and evaluates the score read-only. CRC-clean airborne
  CPR and TC19 are the observation sources. Repaired frames supply neither.

The browser probability cone in `archive/fall-2025/ads/kalman-filter.js` uses a six-state
Kalman model with a fixed per-step process covariance. The receiver model
uses short, irregular sample-clock intervals and needs covariance that
scales with the interval.

## Candidate-gate experiment

Three effects have different experimental treatments in the innovation gate.

| Finding | Receiver experiment |
| --- | --- |
| Forecast error and candidate measurement error describe different quantities. Shared navigation error can make successive position reports agree more closely than their absolute position accuracy suggests. | Log forecast variance and a provisional 12 m per-axis candidate standard deviation separately. Treat their sum as a scoring scale. Fit and validate the decision threshold empirically. |
| Local CPR uses a reference to select a discrete ambiguity cell. | Decode against a recent clean reference from the candidate's own ICAO and check the decoded position is within 20 NM. Keep the existing RF, CRC and spatial checks. |
| Candidate competition and selection by RF likelihood change the residual distribution. | Keep the existing RF-plus-spatial ranking and try the Kalman statistic as an additional veto for the extended search. Run the whole decoder for each threshold. |

The candidate score is squared horizontal residual divided by the sum of the
two per-axis variances. The gate uses the fixed CV forecast and an explicitly
chosen limit via `adsb-demod --kalman-repair-nis-max N`. A limit of zero uses
the legacy spatial path. The ordinary weak-bit search takes priority. Extended
repairs require the corrected ICAO to match the track used to score them.

```sh
cmake --build core/build/bench --target adsb-kalman-repair-study
core/build/bench/bench/adsb-kalman-repair-study 911
core/build/bench/bench/adsb-kalman-repair-study 911 --candidates
```

Each seed generates 12 seconds of noisy IQ with 100 airborne aircraft. All
variants replay the same IQ. An exact match requires the full payload and a
start within four samples. The denominator is airborne DF17 transmissions
missed by the ordinary weak-bit search, including transmissions that yield no
repair candidate. The candidate CSV records the legacy run's scored extended
hypotheses, including both covariance terms, residual, RF cost, bit flips,
reference age and the exact-payload label. These are hypotheses reached by that
run's bounded search. The overall summary counts delivered outputs separately.

| Synthetic seeds 911–913 | Position misses recovered | Unmatched extended outputs | Ordinary exact frames lost |
| --- | ---: | ---: | ---: |
| Legacy position prior | 68 | 0 | 0 |
| Kalman limit 2 | 62 | 0 | 0 |
| Kalman limit 10 | 68 | 0 | 0 |
| Kalman limit 50 | 68 | 0 | 0 |

The ordinary search missed 1,803 airborne position transmissions. Zero
unmatched extended outputs yields an illustrative pooled one-sided 95% bound
of about 0.166% if those opportunities were independent. Messages share flight
and capture conditions, and this denominator includes undetected messages.
Use these results for development. A deployment threshold needs real RF
validation with a prespecified denominator and false-repair target, labeled
wrong candidates, and uncertainty aggregated by session or track. Compare
adaptive process noise or a turning model after measuring which errors dominate
at a comparable false-repair rate.

The December 9 skyline Rx1 raw replay gave a separate check using the Rx2
clean Beast export as an exact-byte corroborating source. Timestamp matching
used the fitted constant offset and 20 Beast ticks (four IQ samples).

| Rx1 variant | Additional airborne positions vs. ordinary | Additional Rx2-corroborated positions | Ordinary positions lost |
| --- | ---: | ---: | ---: |
| Legacy position prior | 283 | 74 | 0 |
| Kalman limit 2 | 277 | 72 | 0 |
| Kalman limit 10 | 283 | 74 | 0 |

The tight limit rejected six additions present with the legacy position prior,
including two corroborated by Rx2. Treat the remaining uncorroborated
positions as unknown because Rx2 may have missed the transmission.

### December 8 paired raw archive

`20261208T211731.461248969_rx1_and_rx2.tar.gz` contains two SC16Q11 members
at 2.4 MS/s. Each channel contains 2,810,839,040 complex samples or
1,171.182933 s. The previously decoded full-capture Beast files contain
36,896 airborne position messages on Rx1 and 30,998 on Rx2. Matching by exact
payload within four input samples gave 17,368 one-to-one pairs at a fitted
median offset of zero samples. These independent channel observations give
corroboration for a subset of the transmissions.

Fresh raw replay from the archive used three 40 s windows starting at 120,
550 and 940 s. Each decoder started with an empty track history. The clean
decodes supported zero median sample offset at all three windows, with
1,934 exact unique-payload timing anchors in total. Each repair was compared
with clean output from the other channel within 20 Beast ticks.

| Variant across both channels | Added airborne positions | Corroborated by the other channel | Same-ICAO payload conflicts | Unverified additions | Ordinary positions lost |
| --- | ---: | ---: | ---: | ---: | ---: |
| Legacy position prior | 338 | 85 | 0 | 253 | 0 |
| Kalman limit 2 | 319 | 82 | 0 | 237 | 0 |
| Kalman limit 10 | 338 | 85 | 0 | 253 | 0 |

These are receiver outputs, summed across the individual channel replays.
Limit 2 dropped 19 legacy additions, three with independent channel
corroboration. The three windows supplied positive repair labels and yielded
no same-ICAO payload conflicts. They are development data for choosing where
to collect and label competing candidates across the longer capture.

The existing full-capture Beast exports also gave 36 complete forecast windows
per channel. At 3–6 s the TC19 Kalman p95 error against each channel's own
withheld broadcasts was 43.50 m on Rx1 and 38.14 m on Rx2, compared with
162.17 m and 164.30 m for the legacy forecast. At 0–1 s the nominal 95% TC19
forecast regions covered 85.80% on Rx1 and 83.93% on Rx2. This test evaluates
position prediction separately from raw candidate selection.

## Evaluation on new data

### Paired candidate labeling and promotion experiment

The paired replay runs four decoders over each channel of the same archive:
clean reference, ordinary weak-bit search, legacy extended repairs, and
same-address Kalman ranking across the eligible extended phases. The trace
records candidate and emitted payloads separately. The scorer uses unique
clean DF17 copies to align clocks and matches each candidate using the
other channel's clean observations at the same event time. An exact copy
corroborates the candidate. A unique different payload with the same ICAO
flags a conflict for inspection. When the other channel lacks either
observation, the candidate remains unverified.

```sh
python3 core/scripts/paired-kalman-replay.py \
  --archive 20261208T211731.461248969_rx1_and_rx2.tar.gz \
  --decoder core/build/bench/tools/adsb-demod \
  --output core/build/kalman-dec08-full
python3 core/scripts/score-paired-kalman.py core/build/kalman-dec08-full \
  --labels core/build/kalman-dec08-full/labels.csv
core/build/bench/bench/adsb-kalman-repair-study 921 --degrade
```

For the wider search comparison, repeat the paired replay in a separate
output directory with `--mode rank-10 --mode wide`. Pass that directory to
the scorer with `--extra`. This compares 16 and 24 weak-bit positions at the
same innovation limit of 10. The RF cost, same-ICAO, CRC, and legacy spatial
checks apply to both. Run `--mode fallback` in a third directory for the
legacy-first variant and pass a second `--extra` to include it. The fallback
uses the legacy 16-position search across the available phases before it
considers a candidate requiring a bit outside that pool. Only the fallback
candidate is subject to the Kalman veto. The synthetic `--degrade` mode attenuates isolated
airborne position transmissions after track warmup and restores background
noise power, preserving the original payloads as exact labels.

Use the ordinary search's delivered DF17 payloads as a regression check. A
default needs a measurable exact-recovery or false-repair improvement at the
agreed error budget, comparable performance on held-out captures, and enough
throughput for the intended receiver. Keep unverified real outputs visible in
the evaluation because corroboration is incomplete.

### Default candidate results

The full 19 min 31 s December 8 archive yielded 4,303 legacy candidate
groups by sample and ICAO. Each group contained one distinct payload. Ranking
alone produced the legacy output on both channels. A 24-position search
with limit 10 added 399 outputs, including 94 exact cross-channel matches,
but lost nine legacy outputs, three corroborated. The legacy-first fallback
recovered the same additions and kept all legacy outputs in both captures.

| Fallback replay | Additional airborne DF17 outputs | Corroborated | Unverified | Same-ICAO conflicts | Ordinary DF17 lost | Legacy airborne DF17 lost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| December 8 full paired archive | 399 | 94 | 305 | 0 | 0 | 0 |
| December 9 paired skyline capture | 66 | 19 | 47 | 0 | 0 | 0 |

The December 8 timing fit used 25,171 unique-payload anchors with a zero
median offset and a p99 timing residual of one Beast tick. The December 9
session was previously used for the initial veto comparison and serves as
a separate-session check for this fallback.

Across 12 synthetic seeds, the fallback recovered 476 exact airborne position
frames beyond the ordinary search, up from 439 with the legacy prior. It kept
all exact legacy frames and emitted zero unmatched extended repairs. Of 1,867
controlled degradation targets, the fallback recovered 77 missed by the ordinary
search, up from 64 with the legacy prior. Three interleaved runs on the same
10 s raw clip measured median CPU cost of 25.63 ns/sample for the legacy path
and 25.34 ns/sample for the fallback. The runs showed no material added CPU cost
on that clip.

The labeled traces can separate reference age, RF cost, and TC19 freshness.
For example, on December 8 Rx1, exact subsecond candidates with RF cost below
6 had p95 normalized innovation of 1.99 with recent TC19 and 3.88 with older
or missing TC19. The available labels characterize the positive distribution.
The 352 unverified real additions leave the real false-repair change unresolved,
so the fallback remains the candidate for promotion and the existing default
continues to serve as the comparison baseline.

### Audit of unmatched companion receptions

`core/scripts/audit-paired-kalman.py` extracts a short raw IQ window from the
companion receiver at every fallback addition. It runs the normal detector
and two relaxed detection profiles with bit repair disabled. The decoder
receives the IQ window only. The scorer compares the resulting payloads
with the candidate after each decode.

| Capture | Unverified before | Newly exact | Newly conflicting | Known exact controls recovered | Time-shift controls labeled |
| --- | ---: | ---: | ---: | ---: | ---: |
| December 8 | 305 | 0 | 0 | 94 / 94 | 0 / 94 |
| December 9 | 47 | 0 | 0 | 19 / 19 | 0 / 19 |

```sh
python3 core/scripts/audit-paired-kalman.py \
  core/build/kalman-dec08-full-v2 core/build/kalman-dec08-fallback-v2 \
  --decoder core/build/bench/tools/adsb-demod \
  --output core/build/kalman-dec08-fallback-v2/companion-audit.csv
```

A companion decode can be unavailable even when the tested channel has
enough evidence to emit a repair. Weak reception or overlapping RF are
possible causes. The audit leaves all 352 original outputs unresolved.
Zero observed conflicts therefore gives no estimate of the error rate
among those outputs.

For a labeled real-IQ replay, start with bursts independently decoded by
both receivers, degrade only the target bursts on the tested channel, and
preserve the earlier track history. Score the legacy and fallback outputs
against the original bytes at each target timestamp. Include both wrong
payloads at known targets and deliberately generated empty or overlap cases
in the evaluation of false emissions. Report the resulting rate for the
controlled replay separately from coverage of natural additions. For
future natural additions, record a synchronized third receiver with
different reception conditions to increase the share with an independent
same-transmission payload label.

### December 9 selected windows and full November 30 replay

The December 9 selected ZIP contains ten SC16Q11 clips across eight
104.17 s windows at 2.4 MS/s. The two receiver pairs start at
10:39:24.164 and 10:48:04.997 on the capture clock. The other six windows
have one receiver. Each window starts with fresh decoder state. The
November 30 recording supplies a separate 807.95 s continuous channel.
Its previously generated readsb decode used `--no-fix` and provides a
second implementation on the same IQ.

```sh
python3 core/scripts/paired-kalman-replay.py \
  --zip 20261209T082030.830621876_video_three_hours_rx1_rx2_and_midway_cam-selected.zip \
  --decoder core/build/bench/tools/adsb-demod \
  --mode clean --mode ordinary --mode legacy --mode fallback \
  --output core/build/kalman-dec09-selected
python3 core/scripts/paired-kalman-replay.py \
  --single rx2_20261130_192146.sc16 --decoder core/build/bench/tools/adsb-demod \
  --mode clean --mode ordinary --mode legacy --mode fallback \
  --output core/build/kalman-nov30-full
python3 core/scripts/score-paired-kalman.py core/build/kalman-nov30-full \
  --reference-beast core/build/real-iq-validation/rx2-verified-full/readsb.beast
```

Use the same scorer on individual ZIP replay directories. It uses the
companion's clean output when both receivers are available. On lone
channels, a separate reference decode can supply corroboration. Without
one, the output counts still measure retention and all additions remain
unverified.

```sh
python3 core/scripts/degrade-kalman-replay.py \
  core/build/kalman-dec09-selected/* core/build/kalman-nov30-full \
  --decoder core/build/bench/tools/adsb-demod --output core/build/kalman-real-degraded
```

The controlled replay uses NumPy and a fixed seed. It selects isolated
CRC-clean airborne positions after twelve seconds of warmup. In paired
windows both receivers must decode the original bytes. Targets for each
aircraft are at least twelve seconds apart. The test attenuates the
recorded burst and adds noise estimated from the immediately preceding IQ.
A separate randomly selected set of targets has its burst replaced by
noise. The CSV scores exact bytes and wrong DF17 emissions within four
samples of each original start. Unchanged targets are flagged in the CSV
and excluded from the impairment totals. This measures errors for
controlled weak bursts and erased starts. Pass `--overlap` and use a
fresh output directory to superimpose delayed CRC-clean bursts from the
same recording onto the attenuated targets. That mode records the donor
payload, delay, and relative amplitude for each overlapping target. Naturally
overlapping traffic and unresolved field additions require their own evidence.

| Controlled condition | Modified transmissions | Erased starts | Ordinary exact | Legacy exact | Fallback exact | Wrong fallback outputs at tested starts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Attenuation, all eleven channel recordings | 3,817 | 606 | 1,898 | 2,060 | 2,078 | 0 |
| Mixed overlap, 10:48:04 pair | 494 | 50 | 155 | 183 | 186 | 0 |
| Strong overlap pilot, 10:39:24 pair | 487 | 41 | 0 | 0 | 0 | 0 |

The fallback preserved all exact legacy recoveries on the modified
transmissions. The strong-overlap pilot used donor amplitude ratios
of 0.7 to 1.5 and never recovered a target in any mode. The mixed test
used donor ratios of 0.15 to 0.80 and delays of 10 to 100 µs.

| Field replay | Fallback additions vs. legacy | Exact reference matches | Unverified |
| --- | ---: | ---: | ---: |
| December 9 two paired windows | 196 | 55 | 141 |
| December 9 six single-channel windows | 291 | — | 291 |
| November 30 full channel, readsb reference | 211 | 0 | 211 |

Across the ten December 9 clean channel replays, nominal 95% regions
from the TC19 filter covered 90.1% of 1,243 subsecond forecasts and 90.3%
of 3,645 forecasts at ages 3–6 s. Maneuver-dependent covariance raised
the latter to 92.9% and subsecond coverage to 90.2%. These results support
further uncertainty calibration for short gaps using held-out sessions.

The companion-only raw audit found no additional labels in either new
pair. The clean companion decodes corroborated 55 of 196 fallback additions,
and the audit reproduced all 55 positive controls. Of the 141 additions
without a companion label, 138 already had a matching candidate with
normalized innovation at or below 2. Two of the 55 verified outputs had
no matching candidate at or below that cutoff. This trace check gives little
reason to tighten the innovation limit to resolve the missing labels.

The 10:51:33 Rx1 window exposed a shared legacy and fallback regression.
At 52.301381 s into the window, a clean TC29 frame started 102.42 µs
after an extended position repair. The default resume point was around
104 µs after the repaired frame's start. The fix tested here resumed at
96 µs after an extended position repair with the default overlap setting.
Only full CRC matches may be emitted in the added scan interval. On a
15 s IQ slice beginning at 40 s, this recovered the missing frame at its
clean timestamp and preserved the existing 12,219 fallback outputs.
The full replay of all eleven channel recordings recovered only that
frame in both repair modes, with zero outputs lost and zero ordinary DF17
losses. Repeating the mixed-overlap test with the fix gave the same exact
recovery and wrong-output counts.

The [December 9 follow-up](../../bench/coherent/DEC09_BATCH.md#why-bounded-repair-skipped-nine-clean-replies)
found the same failure after ordinary weak-bit repairs. The current
decoder checks the final 32 µs of short and long weak-bit repairs for
full CRC matches when using the default overlap.

### False-repair experiment review

The December 14 research report proposes a held-out test of the expanded
legacy-first search. Use all additional airborne DF17 outputs as the target
population. Report the wrong fraction among adjudicated outputs as a
diagnostic, and report unresolved outcomes separately. With `W` confirmed
wrong, `U` unresolved, and `N` total additions, the assumption-free
interval for the observed set is `[W/N, (W+U)/N]`, conditional on accurate
labels. This interval describes missing labels in the sample. A confidence
interval for future traffic requires a separate sampling model.

Across the paired development replays, 168 of 661 additions have exact
companion copies and 493 remain unverified. No same-ICAO conflicts were
observed. The observed-set interval is therefore 0–74.6%. The six
single-channel December windows and the November 30 software cross-check
are separate evidence sources.

| Paired development trace | Exact | Unverified | Corroboration |
| --- | ---: | ---: | ---: |
| RF flip cost below 6 | 64 | 171 | 27.2% |
| RF flip cost at least 6 | 104 | 322 | 24.4% |

This pilot joins each audited emission to a candidate on the tested
receiver clock using exact bytes, the same flip indices, and a four-sample
window. It selects the closest candidate and breaks ties by lower RF cost.
The December 8 capture supplied 399 of the 661 outputs, and the December 9
windows share a parent session. The pooled coverage split describes these
replays and gives little support for a verification model based on RF cost
alone.

1. Freeze the decoder, settings, event definition, and error budget before
   final evaluation. Group clips by original capture session and keep the
   inspected recordings in development. On identical IQ compare ordinary,
   legacy, and fallback outputs by exact bytes and aligned time. Track
   baseline losses separately from wrong additions.
2. Add event logging for eligible legacy failures that yield no candidate
   or emission. The current trace records scored candidates and emitted
   repairs, so it cannot provide the eligible-opportunity denominator.
   Link candidates to events and record veto reasons, RF difficulty, and
   the reference source. Preserve the full output population for audit
   sampling.
3. Sample natural fallback outputs across RF and overlap strata before
   adjudication. Use a synchronized independent RF frontend with different
   reception conditions to improve coverage and require an aligned
   reference payload to declare an error. Retain unresolved cases even
   after sampling. Known-bit replay is a separate stress test. Include
   moderate overlaps that still produce fallback emissions, since the
   strong-overlap pilot produced zero target recoveries.
4. Choose the inference rule before opening the final holdout. For an
   illustrative 0.1% budget, zero wrong outputs in 2,995 independent
   representative labeled emissions gives a one-sided 95% exact upper
   bound below the budget. Repeated aircraft and sessions reduce the
   information in a row count. An all-zero cluster bootstrap cannot provide
   a useful upper bound. Treat design-effect adjustments and models for
   missing labels as sensitivity analyses.

### December 9 early paired validation

The newer selected ZIP contains four consecutive RX1/RX2 pairs, each
104.17 s at 2.4 MS/s. Its SHA-256 is
`e045dd162033a11c29f3e12e7e25d6f0575ce6cf4097f19c81eba0398870f5b0`.
It has the same basename as the earlier selection and different members.
All eight members passed the archive integrity check. Two initial read
failures were recovered by validating and replaying the affected members.

The replay used the overlap-fixed release decoder with the frozen
legacy-first fallback settings of 24 weak-bit positions and innovation
limit 10. It ran the clean, ordinary, legacy, and fallback modes on identical
IQ and reset tracking state at each window boundary. These are unseen
windows from the same December 9 recording session as earlier development.

| Capture-clock start | Added airborne DF17 outputs | Exact companion matches | Unverified |
| --- | ---: | ---: | ---: |
| 08:22:14.997 | 64 | 17 | 47 |
| 08:23:59.164 | 47 | 10 | 37 |
| 08:25:43.331 | 61 | 15 | 46 |
| 08:27:27.497 | 63 | 9 | 54 |
| Total | 235 | 51 | 184 |

There were zero ordinary DF17 losses, zero legacy airborne DF17 losses,
and zero same-ICAO payload conflicts. The companion raw-IQ audit with
repair disabled recovered all 51 positive controls, labeled none of the
51 time-shift controls, and resolved none of the 184 unverified outputs.
A diagnostic search of the companion clean decodes within ±1 ms found no
extra exact matches. Excluding the first 12 s of each window left 48 exact
matches among 215 additions. The companion confirmed 16 of 117 RX1
additions and 35 of 118 RX2 additions. Corroboration for the entire new
batch was 21.7% versus 25.4% in the earlier paired traces, bringing the
cumulative count to 219 exact matches among 896 additions.

```sh
python3 core/scripts/paired-kalman-replay.py \
  --zip 20261209T082030.830621876_video_three_hours_rx1_rx2_and_midway_cam-selected.zip \
  --decoder core/build/release/tools/adsb-demod \
  --mode clean --mode ordinary --mode legacy --mode fallback \
  --output core/build/kalman-dec09-early-pairs
```

Score and audit each child window with the paired scorer and companion
audit above. The controlled replay on all eight channels used
`degrade-kalman-replay.py --overlap` with seed 5812. It tested 1,783
overlapped bursts and 177 erased starts. Ordinary, legacy, and fallback
recovered 502, 580, and 598 exact payloads respectively. The fallback kept
all legacy exact recoveries and emitted zero wrong payloads at the tested
starts.

The natural replay still leaves the deployment false-repair rate
unidentified. The existing trace also lacks the denominator for wrong
outputs per eligible attempt.

### Data separation

1. Use the study above as a repeatable baseline. Add deterministic runs
   with missing and irregular updates, maneuvers, and expiry/reacquisition.
   Compare forecast availability, p50/p95 horizontal error, and empirical
   coverage of prediction regions at the same timestamps. Use separate
   simulator seeds for tuning and evaluation.
2. Replay archived DF17 positions as a development check. Withhold the
   position being predicted and any opposite-parity frame received after
   the query. Treat later clean fixes or exact second-receiver decodes as
   observational references. Use entirely separate capture sessions for
   evaluation after freezing the filter and gate settings.
3. Run identical raw IQ through PR #55 and the challenger. Match exact
   payload and time. Count additional correct frames, previous true
   recoveries lost, false repairs, and processing cost. Use transmitted
   truth for synthetic RF and exact matches from an independent receiver
   for real corroboration. Track prediction error alone cannot establish
   a frame recovery gain.

## References

- Linear state estimation and prediction. [Kalman (1960)](https://doi.org/10.1115/1.3662552).
- Lateral ADS-B state using position, ground speed, and track in projected
  meters. [Olive et al., *Filtering Techniques for ADS-B Trajectory Preprocessing*](https://journals.open.tudelft.nl/joas/article/view/7882).
- ADS-B evaluation of constant-velocity filters and their errors during
  sharp maneuvers. [Yang, Sun and Rajan (2022)](https://research.tudelft.nl/files/124866001/xuzhou2022sitb_full.pdf).

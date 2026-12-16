# Kalman follow-up experiments

December 15, 2026 · IE 421

**Use the turn-aware filter for another independent outage replay. Use a trailing ten-second mean as the carrier benchmark.** The position results improved on real, withheld reports as well as simulated turns. The frequency result repeated across the paired receiver channels. A separate exact-payload experiment found no change from the numerical repair cutoff on the tested inputs. The professor’s end goal remains additional correct weak replies. [Professor’s guidance](../../PROFESSOR_FEEDBACK.md#1-weak-signal-recovery) · [Position replay](../../bench/results/kalman-forecast-pilots/round2/position-replay.csv) · [Carrier comparisons](../../bench/results/kalman-forecast-pilots/round2/carrier-memory.csv) · [Repair comparison](../../bench/results/kalman-forecast-pilots/round2/repair-cutoff.csv)

## 1. When should the filter enter a turn?

We retained the earlier six-second forecast criterion. Sustained turns must improve in both directions and the straight-flight p95 error may rise at most 10% at any of the four cutoffs. Each run has 192 simulated tracks per rate, with rates of 0, ±1, ±2 and ±3°/s. The controls and challengers received identical observations within a seed. The declaration rule remained two consecutive updates with at least 80% probability on the same turn direction. Genovese describes the mode transition probabilities as a design choice separate from the process noise. [First pilot](KALMAN_PILOT_RESULTS.md#1-can-the-filter-detect-a-turn-early-enough-to-improve-the-forecast) · [Genovese, *The Interacting Multiple Model Algorithm for Accurate State Estimation of Maneuvering Targets*](https://secwww.jhuapl.edu/techdigest/Content/techdigest/pdf/V22-N04/22-04-Genovese.pdf) · [Model and generator](maneuver_forecast_study.py)

| Change tested | Straight-flight cost | What happened during turns |
| --- | --- | --- |
| Lower entry probability from 2% to 0.2% per half-second, seeds 42111–12 | Worst six-second p95 increase over constant velocity fell from 11.93% to 1.98% across both seeds and all cutoffs. | Mid-turn p95 improved at every rate relative to constant velocity. Correct declarations at ±1°/s fell from 21/768 to 0/768. |
| At 0.2% total entry probability, split the turn probability across ±1 and ±2°/s modes, seeds 42113–14 | Worst six-second straight-control increase was 2.1% with five modes. | The five-mode filter declared 232/768 gentle turns versus 0/768 with three modes on the same tracks. Among detected gentle turns, median onset delay was 14–15 s in a 20 s turn. At ±2°/s it declared 709/768 versus 724/768 with three modes. |

The five-mode filter passed the forecast criterion on these two seeds while missing 536 of the 768 gentle turns. Its probability of leaving a turn, initialization mass in straight flight, process noise, measurement noise and time to expiry match the three-mode comparison. The direction score sums the probabilities of all modes turning the same way. These synthetic labels establish when a declaration was late or missed. [Full results by seed, rate, cutoff and horizon](../../bench/results/kalman-forecast-pilots/round2/maneuvers.txt) · [Switching and declaration code](maneuver_forecast_study.py)

### Does the forecast improvement survive real update timing?

On the four previously studied December 9 RX1 clips, we froze the 0.2% models and replayed the clean frames at their actual times. In each complete 32 s window the filters observed the first 20 s. The scorer picked the global airborne position report closest to six seconds after cutoff within ±0.25 s and forecast to its exact timestamp. All models saw the same global positions and TC19 ground velocities. We required two historical fixes and two velocity reports after the last restart, and a fix no more than ten seconds old at the forecast time. [Replay and eligibility rules](replay_maneuver_forecasts.py) · [Source IQ, clean decoder settings and archive checksum](POSITION_PRIOR.md#december-9-early-paired-validation)

| RX1 clip start | Scored / reference queries | Constant velocity p95 | Three modes p95 | Five modes p95 |
| --- | ---: | ---: | ---: | ---: |
| 08:22:14 | 72 / 82 | 36.18 m | 35.50 m | 35.70 m |
| 08:23:59 | 72 / 78 | 58.90 m | 27.17 m | 27.17 m |
| 08:25:43 | 94 / 101 | 83.87 m | 60.22 m | 68.37 m |
| 08:27:27 | 83 / 91 | 64.74 m | 58.29 m | 54.54 m |

Both turn-aware models reduced p95 on all four clips. The relative order of the three- and five-mode models varied. Only 20 of 321 scored forecasts had a pre-cutoff course change of at least 0.8°/s under the scorer’s velocity-history rule. That rule is a descriptive proxy. The field reference is another aircraft broadcast and several forecasts can come from the same flight. Reserve a different session with independently labeled turns before selecting a model for maneuver declarations. [Per-clip errors, coverage, radii and course-change subsets](../../bench/results/kalman-forecast-pilots/round2/position-replay.csv)

## 2. How much carrier history should the forecast use?

We repeated the raw-carrier comparison on identical clean DF17 bursts and varied only when the estimators forgot old data. Each update uses earlier measurements of the same address, requires five previous qualifying bursts and restarts after a gap over three seconds. We retained the prior quality cuts and Kalman noise settings. The full-history and ten-second block-reset comparisons use their intersection of eligible bursts. The trailing-mean comparison has its own, usually larger, matched cohort. This design follows the rolling-origin principle of scoring a forecast before observing the next value. [Scorer](score_carrier_memory.py) · [Original settings](score_carrier_forecasts.py) · [Hyndman & Athanasopoulos, time-series cross-validation](https://otexts.com/fpp3/tscv.html)

- **Continuous versus periodically reset.** On November 30 RX2, continuous mean/Kalman p95 errors were 382.30/289.69 Hz. Resetting both at each ten-second boundary gave 287.44/291.54 Hz on the same 54,438 bursts. The ranking also reversed on every December 9 RX1 clip. The earlier comparison’s apparent dependence on the recording can therefore be reproduced by changing available history within a recording. These raw-frequency counts include bursts without prior track geometry, which the earlier Doppler study excluded. [Paired p95 values and window counts](../../bench/results/kalman-forecast-pilots/round2/carrier-memory.csv) · [Earlier geometry-qualified comparison](KALMAN_PILOT_RESULTS.md#2-does-past-receiver-relative-motion-improve-the-next-carrier-forecast)
- **Trailing mean.** To avoid losing five observations at every artificial block boundary, we tested a mean of eligible bursts from the preceding ten seconds. We fixed the interval before inspecting December 9 RX2. It beat continuous Kalman p95 on all four RX2 clips by 6.01–8.03 Hz, scoring 43,768 of 43,778 opportunities available to continuous Kalman. It also beat continuous Kalman on the four RX1 clips and the November 30 stream. The December 9 channels observed overlapping transmissions from one session, and November 30 was already used for development. This supports a receiver-relative forecasting baseline on clean bursts. Testing whether it helps detect weak bursts requires predecode measurements and known or independently corroborated payloads. [Results with paired denominators](../../bench/results/kalman-forecast-pilots/round2/carrier-memory.csv) · [Receiver evidence requirements](RF_FUSION_REQUIREMENTS.md)

## 3. Does the numerical cutoff explain the fallback repair gains?

The earlier comparison changed both the search width and the use of Kalman information. Here both fallback variants use the same 24-position search pool, CRC, same-address rule, score availability, Kalman ranking and legacy-first priority. Only the numerical innovation ceiling changes, from 10 to an effectively open finite limit. We also retained the legacy 16-position search as a reference. [Prior ambiguity](KALMAN_PILOT_RESULTS.md#3-what-does-the-existing-kalman-repair-gate-contribute-on-known-payloads) · [Paired benchmark and frame comparison](kalman_repair_study.cpp)

- **Known synthetic payloads.** Across four new degraded-IQ seeds, ordinary decoding missed 3,143 airborne position transmissions. Legacy recovered 196, and each fallback variant recovered 216. Both produced identical ordered sequences of sample positions and payloads on every seed, preserved all exact legacy outputs, and produced zero unmatched extended position repairs. Both also produced 110 unmatched outputs overall. These seeds show that the numerical ceiling contributed none of the 20 additional recoveries. The comparison leaves the value of requiring an available Kalman score and using it for ranking open. [Counts by seed](../../bench/results/kalman-forecast-pilots/round2/repair-cutoff.csv)
- **Real IQ.** We repeated the cutoff comparison on the first 104.17 s December 9 RX1 clip using the pinned experimental decoder. Both emitted 79,530 frames and byte-identical Beast output. This establishes equality on that clip. The correctness of every emitted frame and the field false-repair rate remain unknown. Keep the current gate pending a known-truth test with plausible competing candidates. [Output checksums](../../bench/results/kalman-forecast-pilots/round2/field-cutoff.txt) · [Field-label limits](POSITION_PRIOR.md#data-separation)

## Reproduce

Run from the repo root. Use the earlier research note to build the repair-disabled carrier tool in `$work` and the earlier pilot to regenerate `$work/nov30.csv`. Build the repair library from `5ff6057c423a0b9673edbcee65fd26eae1b915df` in `$repair_dir` as in the pilot. Compile the **working-tree benchmark** against that library for the new paired-cutoff option. The code changes are offline. [Carrier build](KALMAN_NEXT_EXPERIMENTS.md#reproduce-the-measurements) · [Pinned repair library and November 30 inputs](KALMAN_PILOT_RESULTS.md#reproduce)

```sh
out=$(mktemp -d)
python3 -m unittest discover -s core/bench -p test_forecast_studies.py
for seed in 42111 42112; do
  for entry in .02 .002; do
    python3 core/bench/maneuver_forecast_study.py --seed "$seed" --per-rate 192 --turn-entry "$entry" > "$out/$seed-$entry.txt"
  done
done
for seed in 42113 42114; do
  python3 core/bench/maneuver_forecast_study.py --seed "$seed" --per-rate 192 --turn-entry .002 > "$out/$seed-three.txt"
  python3 core/bench/maneuver_forecast_study.py --seed "$seed" --per-rate 192 --turn-entry .002 --gentle-modes > "$out/$seed-five.txt"
done

for clip in core/build/kalman-dec09-early-pairs/*/rx1-clean.beast; do
  dir=${clip%/*}
  stem="$out/${dir##*/}"
  core/build/release/tools/adsb-beast-import "$clip" -o "$stem.rec"
  core/build/release/tools/adsb-decode "$stem.rec" -o "$stem.jsonl"
done
python3 core/bench/replay_maneuver_forecasts.py "$out"/*.jsonl

set -o pipefail
archive=20261209T082030.830621876_video_three_hours_rx1_rx2_and_midway_cam-selected.zip
for rx in rx1 rx2; do
  for start in 082214 082359 082543 082727; do
    unzip -p "$archive" "*_20261209T${start}.*_20261209T*_${rx}.dat" |
      "$work/clean-carrier" - --format sc16q11 --rate 2400000 --out "$out/dec09-$rx-$start.csv"
  done
done
python3 core/bench/score_carrier_memory.py "$work/nov30.csv" "$out"/dec09-*.csv

c++ -std=c++20 -O2 -ffp-contract=off -I"$repair_dir/core/include" core/bench/kalman_repair_study.cpp \
  "$repair_dir/build/libadsb_core.a" -o "$out/compare-repair"
for seed in 42121 42122 42123 42124; do
  "$out/compare-repair" "$seed" --degrade --compare-cutoff
done
cmake --build "$repair_dir/build" --target adsb-demod
for limit in 10 1e300; do
  unzip -p "$archive" '*_20261209T082214.*_20261209T*_rx1.dat' |
    "$repair_dir/build/tools/adsb-demod" - --format sc16q11 --rate 2400000 --kalman-repair-fallback \
      --kalman-repair-pool 24 --kalman-repair-nis-max "$limit" --beast "$out/gate-$limit.beast"
done
cmp "$out/gate-10.beast" "$out/gate-1e300.beast"
```

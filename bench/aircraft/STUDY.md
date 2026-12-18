# Chicago historical trajectory study

This offline benchmark compares historical motion, a compact LSTM, route clusters and spatial residual predictors with the gateway's existing ProbabilityCone. It uses the five-day ORD/MDW task in the historical project plan (README_UPDATES.md §22.7 at f5f5e77) and the held-out days and aircraft, calibration and alert questions in PROFESSOR_FEEDBACK.md §4. [Measured results](RESULTS.md) include unfavorable outcomes. No gateway or tracker behavior changes.

## Reproduction

From the repository root use Linux or WSL2 with Bash, gzip, Node 22+ and Python 3.12. Tested with Node 24, NumPy 2.3.5 and Matplotlib 3.10.8. Use a private directory, about 8 GB of available memory and room for the feed, FAA archive and compressed features. The five-day capture, derived tracks and FAA download are not included. Use the existing build and recording instructions to produce a little-endian length-prefixed v1 replay stream (adsb-replay --out). Use one chronologically ordered, non-conflated stream from the same tracker and receiver configuration. The input can be gzip compressed. Do not supply raw Beast data directly.

```bash
python3 -m venv "$PRIVATE/env"
source "$PRIVATE/env/bin/activate"
python3 -m pip install numpy==2.3.5 matplotlib==3.10.8
python3 -m unittest discover -s bench/aircraft -p test_research.py
node --test bench/aircraft/research_windows.test.mjs
bash bench/aircraft/study.sh "$FEED" 414744576184333 "$NASR" "$PRIVATE/new-study"
```

The number is the first recording event in nanoseconds for the studied capture. It is not Unix time. The analytical pipeline is specific to the October 29 through November 26, 2026 FAA cycle. Obtain the October 29 subscription ZIP from the [FAA NASR directory](https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/). nasr.py checks the archive SHA-256. Use matching sources and date provenance before applying this design to other captures.

The fresh output directory contains counts.json, geometry.json, routes.json, forecast.json, intent.json and forecast.png. Keep private.gz local. It contains private window features with numeric addresses. The binary features use 33 little-endian float32 columns in the order documented in holdout.py. Use a little-endian host. For a repeat fit run OPENBLAS_NUM_THREADS=1 python3 bench/aircraft/holdout.py "$PRIVATE/new-study/private.gz". No external learning service or model download is used.

## Selection and fitting

* The reader uses the existing generated Python feed codec. Split ICAO airborne tracks at deletion, new track, ground transition, reversed time or gaps over 120 s. Keep changed positions with altitude. Require 90 s duration, at least 1,000 ft endpoint altitude difference and the low endpoint within 8 km of ORD or MDW and below 3,000 ft. These retrospective cohorts introduce selection bias. They are not complete flights or verified destinations. No endpoint field, procedure or future position is a forecast input.
* Train on the first three 24-hour periods, calibrate on the fourth, and test on the fifth. Boundaries use integer event milliseconds. Exclude straddling segments. Four fits per horizon hold out ICAO address modulo four from both training and calibration for the corresponding day-five fold. Each test address is scored once per horizon across folds. Reused addresses, segmentation and shared weather can violate independence. This is a stricter reanalysis of an already inspected recording.
* Use 45–60 seconds of observations, at least 30 seconds between forecast origins, and gaps no longer than 15 seconds through the horizon. Only the future target is linearly interpolated in ECEF. All models score identical windows. The gateway provides the actual Kalman prediction at 30, 60 and 120 seconds. No skipped window is treated as a successful forecast.
* History A fits one coefficient to the change between two successive velocity estimates. The spatial predictor learns residual displacement above recent constant velocity in fixed latitude, longitude and heading cells, shrunk by five zero residuals. Unseen cells use constant velocity. The pooled hybrid fits one clipped least-squares weight between this predictor and Kalman per horizon and fold. A second fit stratifies by current NACp with pooled fallback below 100 calibration windows. It uses no parked-aircraft scales.
* The cluster baseline learns 64 k-means centroids on position, altitude and velocity, then averages residuals per cluster with the same shrinkage. The NumPy LSTM uses four successive ECEF velocity vectors from observation-index quartiles, eight units, a linear residual output, four epochs of Adam and seed 421. It is a bounded baseline rather than an optimized architecture. Fitted scaling uses training targets only.
* Calibration radii are empirical 50th, 80th and 95th percentiles of calibration-day hybrid errors. Day-five coverage is descriptive. The same calibration rows also set blend weights. Confidence intervals resample mean paired error differences by address with replacement, 2,000 times using seed 421. They do not correct for test-day reuse, model selection or correlated traffic. Window-weighted means and equal-address differences answer different questions.

## Published procedures and endpoint hypotheses

The [FAA d-TPP cycle 2611](https://aeronav.faa.gov/d-tpp/2611/xml_data/d-TPP_Metafile.xml) covers the reported capture dates. Review [O'Hare Nine](https://aeronav.faa.gov/d-tpp/2611/00166OHARE.PDF), [its continuation](https://aeronav.faa.gov/d-tpp/2611/00166OHARE_C.PDF) and [Midway Eight](https://aeronav.faa.gov/d-tpp/2611/00081MIDWAY.PDF). Both departures involve radar vectors. NASR lacks a fixed departure waypoint chain for these two entries. The GCO DME screen interpolates first observed outward crossings across gaps of at most 15 s, using approximate slant range and reported altitude. The Midway screen looks for at least 15 s near 3,000 ft (±100 ft, gaps at most 5 s before a report above 3,500 ft). Pressure setting, clearance and vectors are unknown. Neither screen measures compliance.

The FAA STARDP layout supplies main-body geometry. Assign a geometric candidate only for three consecutive published fixes visited in order within 1 NM each and no more than ten minutes between visits. Multiple matches are ambiguous. Transitions and two-fix bodies cannot be resolved. Runway-end hypotheses use the low endpoint and 20–35 seconds of movement, minimum 400 m, within 6 km of a threshold, 300 m cross-track and 15 degrees of true alignment. Retain ambiguous parallels. ORD entries 10X and H1 lacked required geometry and were omitted.

For each eligible descent segment use the first history with a 60-second target. Estimate the retrospective MDW endpoint label or an ENDEE8 geometric match among MDW segments using 15 nearest training histories and a one-count prior on each outcome. ENDEE8 is exploratory, selected after inspecting the route distribution. Inputs can already cover part of a route. These are conditional label probabilities, not clearance or touchdown forecasts. intent.json reports Brier scores, five reliability bins and counts at 0.5, 0.7 and 0.9 confidence. Actual clearance confirmation requires independent records. It is not a prerequisite for evaluating geometric trajectory prediction.

Codex assisted with study design, code, analysis and tests. The original gateway, replay and protocol authors retain credit for the shared infrastructure.

Forecast windows select the cone point at its reported time in seconds.
A missing horizon stops the export. The address bootstrap in holdout.py
and aircraft_pairs.py now omits bootstrap95_m below ten addresses, matching
precision.py. Keep point estimates and address counts. In particular the
historical ORD descent result at 120 seconds has only three addresses.
Treat its previously tabulated interval as descriptive only.

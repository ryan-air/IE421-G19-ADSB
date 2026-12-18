# Chicago route hypotheses in the Kalman forecast

For qualifying airborne tracks, the Kalman panel shows a six-second alternative along a published leg and its distance from the turn-aware endpoint. At five minutes it gives the alternative coordinates when a compatible path continues that far. Both use the existing Kalman forecast as the motion estimate. The default position, height, Doppler and calibrated six-second containment still come from the existing models. An alternative has no calibrated probability. [Forecast implementation](../../../gateway/src/flight_models.mjs)

## Navigation data and vectoring

The two bundled FAA CIFP cycles took effect on October 29 and November 26, 2026. Together the extracts contain 664 distinct named positions, 1,082 directed airway segments, 92 coded SID paths and 157 coded STAR paths. The latter are counts of paths and transitions, including paths shared across airports. The generator retains consecutive track-to-fix legs and the fixes defining them. It breaks a procedure at a vector, unsupported leg, missing fix or transition boundary. It keeps eligible straight V, J, T and Q airway segments with their coded level, altitude and direction restrictions. Terminal procedures cover ORD, MDW, PWK, UGN, GYY, ARR, DPA, LOT and RFD. The matcher searches within 130 NM of O’Hare. [FAA CIFP product](https://www.faa.gov/air_traffic/flight_info/aeronav/productcatalog/digitalproducts/cifp/) · [FAA cycle archive](https://aeronav.faa.gov/upload_313-d/cifp/) · [Regional data generator](../../navigation/build_chicago_routes.py)

O’Hare Nine and Midway Eight use radar vectors. The model suppresses route hypotheses on climbs below 8,500 ft within 12 NM of either airport. These distances are experimental settings. Regional departures with a published fix sequence can qualify after observed flight establishes the track. On Chicago Executive’s JORJO Five, for example, the coded segment from JILYN to JORJO can qualify. The vector leading to JILYN supplies no fixed lateral path. [O’Hare departure](https://www.faa.gov/aero_docs/dtpp/2612/00166OHARE.PDF) · [Midway departure](https://www.faa.gov/aero_docs/dtpp/2612/00081MIDWAY.PDF) · [JORJO Five](https://aeronav.faa.gov/d-tpp/2612/05028JORJO.PDF) · [FAA vectoring guidance](https://www.faa.gov/air_traffic/publications/atpubs/atc_html/chap5_section_6.html)

The matcher requires three or more fixes spanning at least nine seconds, a fix within two seconds, recent ground-velocity reports and forward progress. It checks cross-track distance, motion along the leg, course agreement, climb/descent and selected-heading changes. It reevaluates each forecast using only reports received by the cutoff. A conflicting course, growing lateral deviation, emergency, or competing branch with a substantially different endpoint removes the hypothesis. Aircraft may qualify again once their recent history agrees. The route receives at most 35% weight and can shift an endpoint by at most 24 m at six seconds or 1.2 km at five minutes. The adjustment preserves the observed lateral offset and uses the Kalman endpoint to set travel distance. Similar geometry can fit several routes. ADS-B supplies no ATC clearance in these experiments. [Matcher](../../../gateway/src/chicago_routes.mjs) · [Regression tests](../../../gateway/test/chicago_routes.test.mjs)

Live and dated ADSBREC sessions select the chart cycle from the observation’s UTC time. The local converter also recognizes the team’s dated receiver filenames and dated SigMF captures. For a day-only label it requires the entire possible interval, including time-zone and duration allowances, to fit one cycle. An unknown date, missing cycle or forecast crossing the cycle boundary yields the motion-only forecast. Chart data loads locally. [Clock transport](../../../gateway/src/forecast_observations.mjs) · [Capture import](../../iq-gui/map_capture.py)

## Replay comparison

The reference was a later decoded airborne global CPR position. Each row compares endpoints for the same aircraft and cutoff. A trial is a forecast, and one aircraft can contribute several trials. The counts do not identify the aircraft’s assigned route or establish that ATC issued a vector. [Scorer and eligibility rules](../../../core/bench/score_endpoint_probability.mjs)

| Six seconds | Matched / eligible | Motion median (m) | Route median (m) | Within 100 m, motion / route |
|---|---:|---:|---:|---:|
| Nov 30 RX1 | 105 / 524 | 8.91 | 8.33 | 105 / 104 |
| Dec 8 RX1 | 124 / 761 | 10.31 | 10.13 | 123 / 123 |
| Dec 9 RX1, five clips | 121 / 740 | 7.42 | 7.76 | 121 / 120 |
| Dec 14 RX1 | 41 / 192 | 6.81 | 7.40 | 41 / 41 |
| Nov 19 evening | 677 / 4,666 | 8.11 | 8.57 | 677 / 677 |

| Five minutes | Matched / eligible | Motion median (km) | Route median (km) | Cases with lower route error |
|---|---:|---:|---:|---:|
| Nov 30 RX1 | 9 / 190 | 4.03 | 4.02 | 7 / 9 |
| Dec 8 RX1 | 6 / 289 | 5.30 | 5.37 | 3 / 6 |
| Nov 19 evening | 101 / 2,816 | 1.35 | 1.84 | 42 / 101 |

The December 9 and 14 clips were too short for five-minute scoring. In an earlier iteration, the route hypothesis extrapolated distance from the last reported ground speed. On the November 19 evening replay that alternative improved 36 of 101 five-minute matches. Keeping the Kalman forecast distance raised this to 42 of 101. The final route alternative reduced five-minute p95 error there from 13.19 to 12.96 km while increasing median error. These are exploratory comparisons on the same recordings. The panel therefore retains measured-motion forecasts as primary.

## Reproduction

Download the two listed FAA archives. The generator writes their SHA-256 digests and validity dates into the dataset. Use the [existing replay inputs](flight-observations.md#reproduction) and run the two arms together per date. The noon timestamps below select the known recording day where only the day is needed to resolve the cycle.

```sh
python3 bench/navigation/build_chicago_routes.py CIFP_261029.zip CIFP_261126.zip -o gateway/src/chicago_navdata.mjs
node core/bench/score_endpoint_probability.mjs --routes-at 2026-11-19T23:36:00Z evening.jsonl
node core/bench/score_endpoint_probability.mjs --routes-at 2026-11-30T12:00:00Z 20261130_rx1-clean.beast.jsonl
node core/bench/score_endpoint_probability.mjs --routes-at 2026-12-08T21:17:31Z 20261208_rx1-clean.beast.jsonl
node core/bench/score_endpoint_probability.mjs --routes-at 2026-12-09T12:00:00Z observations/20261209*rx1.jsonl
node core/bench/score_endpoint_probability.mjs --routes-at 2026-12-14T12:00:00Z observations/20261214*rx1.jsonl
```

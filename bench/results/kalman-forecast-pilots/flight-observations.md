# ADS-B forecast observations and replay results

## What enters each estimate

The six-second comparison retains the constant-velocity horizontal reference.
The adaptive horizontal IMM compares straight flight, left and right turns, and
a constant-acceleration hypothesis initialized from accepted velocity changes.
Emitter category sets a provisional process-noise prior. When category is absent,
the existing aircraft-type lookup can identify light aircraft or rotorcraft.
ICAO address associates reports and callsign labels the track.
[Horizontal filter](../../../gateway/src/turn_forecast.mjs)

Each fix carries its reported quality at receipt. For ADS-B versions 1 and 2,
the estimator converts the NACp and NACv horizontal 95% bounds to provisional
per-axis variances using an isotropic Gaussian and a noise floor. Version 0
uses the applicable uncertainty categories. Unknown and reserved codes use
fallback variances. Position updates undergo a normalized innovation check
across the modes. Positive NIC and SIL permit a wider innovation gate;
neither indicator is a Gaussian variance. The thresholds, process noise and
floors are estimator parameters. [Accuracy and integrity definitions](https://mode-s.org/1090mhz/content/ads-b/7-uncertainty.html) · [Implementation](../../../gateway/src/turn_forecast.mjs)

TC 9–18 and 20–22 contribute airborne positions with separate pressure and
GNSS height datums. The vertical state estimates height, climb rate and
GNSS-minus-pressure-height bias. TC 19 supplies ground velocity, vertical
rate and source, and observed height difference. A wind observation requires
overlapping ground velocity, TAS and a true-referenced ADS-B heading within
two seconds. A recent wind observation can bridge a short ground-velocity gap.
IAS and unresolved or magnetic heading remain aircraft context. TC 5–8 runs a
separate horizontal surface filter and an air/ground transition clears history.
[Altitude datums (ICAO)](https://www.icao.int/APAC/Documents/Meetings/2008/ADSB_SITF7rpt.pdf#page=91) · [Velocity reports](https://mode-s.org/1090mhz/content/ads-b/5-airborne-velocity.html) · [Surface messages](https://mode-s.org/1090mhz/content/ads-b/4-surface-position.html) · [Models](../../../gateway/src/flight_models.mjs)

The five-minute projection uses recent ground motion. For engaged autopilot with
a valid selected altitude, altitude-hold or VNAV, and a reported pressure setting,
it can stop the climb/descent at the selected altitude. The conversion to
pressure altitude assumes standard atmosphere with the reported altimeter setting.
The selected heading's absolute north reference is ambiguous. The model uses a
change in the selected heading only when recent ground course corroborates its
direction and LNAV and approach are disengaged. A fresh emergency or active
resolution advisory suspends intent guidance. An operational TCAS flag alone
does not indicate an active advisory. [Selected heading reference](https://sources.debian.org/src/readsb/3.14.1630%252Bgit20240609.adc080d-1/README-json.md/) · [TC 28 resolution advisories](https://www.eurocontrol.int/sites/default/files/2025-07/asterix-adsbtr-cat021-part12-v2-7.pdf#page=79) · [Forecast logic](../../../gateway/src/flight_models.mjs)

Doppler at +6 s projects the forecast velocity onto the receiver-to-aircraft
line of sight in WGS84 Earth-centered coordinates. The output in Hz is
−1090 MHz × range rate / speed of light, positive on approach. It requires
receiver coordinates and height plus GNSS or bias-adjusted aircraft height.
It excludes transmitter and receiver oscillator offsets. Tests check direction,
magnitude, and missing geometry. [Geometry and tests](../../../gateway/test/flight_models.test.mjs) · [Existing receiver signal model](../../../core/src/sim/iq.cpp)

## Replay verification

References are later decoded positions and heights. Surface trials include
accepted local CPR fixes. Airborne references use global CPR. Repeat forecasts
can come from the same aircraft. Run the scorer separately per split.
[Scorer and eligibility rules](../../../core/bench/score_endpoint_probability.mjs)

| Six-second horizontal error ≤100 m | November 30 + December 8 RX1 calibration | December 9 + 14 RX1 check | Separate evening recording |
| --- | ---: | ---: | ---: |
| Lower course change, constant velocity | 1223/1231 | 857/860 | 4419/4432 |
| Lower course change, adaptive IMM | 1219/1222 | 850/851 | 4405/4410 |
| Higher course change, constant velocity | 35/63 | 45/81 | 184/256 |
| Higher course change, adaptive IMM | 55/63 | 72/81 | 245/256 |

The six short later RX1 clips supplied 14 surface forecasts, with median
horizontal error 29.5 m. They were too short for five-minute scoring. The
evening recording supplied 134 surface trials (median 4.7 m, p95 31.0 m)
and 2,816 five-minute airborne trials (median horizontal error 3.66 km, p95
21.20 km). Median vertical error was 750 ft with intent and 767 ft with linear
height extrapolation. The altitude-capture branch activated on 65 of those
2,816 trials. On the two earlier RX1 recordings, 479 five-minute trials had
8.22 km median horizontal error, p95 27.74 km. These measurements do not
establish five-minute point precision or calibrate a surface, wind-assisted
or five-minute containment probability. RF frequency errors were not separately
labeled in these decoded position replays.

During a December 8 RX1 dashboard replay, a browser joining mid-stream saw
46 located aircraft. Of the airborne tracks, 42 carried supplemental motion
and 41 carried intent at that snapshot. Selecting a track displayed its
five-minute projection, selected altitude and heading, and pressure setting.
The archive had no receiver geometry, and the panel reported Doppler unavailable.
A second replay of the same stream with a test antenna at 41.88° N,
87.63° W and 180 m ellipsoid height produced +505 Hz for one selected
track. This exercises the path from recording header to browser.

The native suite passed 517 tests on macOS and skipped six Linux transport
tests. The gateway and dashboard JavaScript suites passed 97 and 11 tests
respectively.

## Reproduction

Build the current native tools. Decode the RX1 streams from the retained
`turn-default/clean-beast.zip` using `adsb-beast-import` and `adsb-decode`.
Use the retained RX1 JSONLs in the `dec09-replay` and `dec14-192114`
observation ZIPs for the short later split. The supplemental validation uses
`core/build/real-beast-pilot/evening.adsbrec` from the original workspace.
Its SHA-256 digest is
`576366bca6a8ead64491b90bc4bd3067e8199a9e280477d2a2e5d0d2fd8e2589`.
Run from the repository root.

```sh
node core/bench/score_endpoint_probability.mjs "$calibration"/*rx1*.jsonl
node core/bench/score_endpoint_probability.mjs "$later"/observations/*rx1.jsonl
core/build/release/tools/adsb-decode "$evening_recording" -o "$later/evening.jsonl"
node core/bench/score_endpoint_probability.mjs "$later/evening.jsonl"
```

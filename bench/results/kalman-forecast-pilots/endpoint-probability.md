# Six-second endpoint probability

This table records the earlier three-mode experiment at commit `e8af645`.
The dashboard now uses the [adaptive model and recalibrated probabilities](flight-observations.md).

The dashboard estimates how often a later reported position falls within
100 horizontal metres of each filter's six-second endpoint. It uses observed
frequencies from RX1 on November 30 and December 8. December 9 (five clips)
and December 14 (one clip) were reserved for checking these frequencies.
The unit is a forecast. Multiple forecasts can come from the same aircraft.
The reference is a withheld decoded ADS-B global position, with no independent
surveyed position or altitude comparison. [Scoring code](../../../core/bench/score_endpoint_probability.mjs)

| Recent course change | Filter | Estimate shown (earlier RX1) | Later RX1 hits |
| --- | --- | ---: | ---: |
| Lower | Constant velocity | 99.4% (1,223/1,231) | 99.7% (857/860) |
| Lower | Turn-aware | 99.6% (1,217/1,222) | 99.9% (850/851) |
| Higher | Constant velocity | 55.6% (35/63) | 55.6% (45/81) |
| Higher | Turn-aware | 81.0% (51/63) | 85.2% (69/81) |

The scorer takes the first eligible-time reference fix in each 32-second block,
starting 26 seconds into each clip. Both filters receive only reports in the
20 seconds ending exactly six seconds before that fix. The estimate requires
two positions and a latest position at most four seconds old. Course change
uses the first and last velocity reports in the preceding six seconds, at least
three seconds apart and each at least 35 m/s. A change of at least 0.8 degrees
per second puts a track in the higher group. A filter needs 30 calibration
trials in its group. Ineligible tracks show no estimate. Each turn-aware trial
also requires the filter to produce a forecast. [Forecast implementation](../../../gateway/src/six_second_forecast.mjs)

These percentages describe the two groups. The higher-change estimate is based
on only 63 calibration forecasts. Receiver coverage, reporting cadence, and
aircraft mix can affect how well either group represents a new track. The replay
uses individual decoded reports while the dashboard can receive sampled snapshots.

## Reproduce

From the retained research archives, decode the two RX1 Beast streams in
`turn-default/clean-beast.zip` using `adsb-beast-import` followed by
`adsb-decode`. Extract the RX1 observation JSONLs from
`dec09-replay/observations.zip` and `dec14-192114/observations.zip` to
a separate validation directory. Run each split separately from the repository root.

```sh
node core/bench/score_endpoint_probability.mjs "$calibration"/*rx1*.jsonl
node core/bench/score_endpoint_probability.mjs "$validation"/observations/*rx1.jsonl
```

The scorer prints hit and trial counts for constant velocity and turn-aware, in
that order, for every file and for the pooled split.

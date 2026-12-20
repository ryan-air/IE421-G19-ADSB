# Conditional coverage in controlled outages

Run python3 bench/aircraft/outage_radii.py "$OUT/tangent.gz" 760344576
after TANGENT.md and python3 -m unittest discover -s bench/aircraft
-p test_outage_radii.py. Python 3.12, NumPy. Day five was examined
previously. Use the first 12 h for calibration, second 12 h for scoring.
Exclude targets within three seconds of each right edge to allow for
interpolation. Cross-fit by hex address modulo four, excluding that
fold from each fit. Reject shared addresses or segments within each split.
This is a retrospective endpoint-selected cohort, without a new recording.

For each of gateway, original turn and tangent point estimates, take the
ceil(0.95(n+1)) order statistic of earlier 3D errors. Compare a common
radius with separate radii inside and outside the origin's 1–6 degree/s
gate, pooling below 100 observations or ten addresses (never triggered).
Raw is the existing gateway sphere used in OUTAGE.md. Score radial
quantiles using pinball loss in metres, 0.95 times underestimation or
0.05 times overestimation. Lower is better. No fitted radius changes
the point forecasts or the live cone.

|s|All|Active|Raw all %|Raw active %|Pooled active %|Conditional active %|Conditional all %|Raw / pooled / conditional gateway loss|
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|1|17415|863|100|100|78.10|94.67|96.27|2.26 / 0.68 / 0.64|
|2|17265|861|100|100|53.77|94.08|96.19|3.61 / 1.04 / 0.80|
|5|17089|855|100|100|37.08|93.22|96.11|8.47 / 3.22 / 1.78|
|10|16933|856|99.96|99.18|39.37|93.34|95.68|18.37 / 9.98 / 5.43|
|20|16679|853|98.98|82.30|48.77|94.37|95.52|44.19 / 32.03 / 20.31|
|30|16439|846|96.68|60.64|54.26|93.85|95.55|64.68 / 62.65 / 44.32|
|60|15713|841|95.32|60.76|64.33|95.96|95.76|181.45 / 183.54 / 145.22|

Several active strata miss nominal coverage even after conditioning.
Active is a history-based indicator, not a verified maneuver. Repeated
observations, overlapping forecasts, weather and traffic changes violate
simple exchangeability. No coverage guarantee. Codex assisted with
research design, implementation and testing.

## Fixed-fit sensitivity

The same command also summarizes active rows in three four-hour blocks
and weights addresses equally. With fitted radii held fixed, resample
address-level mean paired coverage differences 1000 times, seed 421.
Intervals reflect address mix only. At 30 s across 168 addresses the
equal-address change was +27.75 points (23.96–31.44). The last block
reached only 92.58% conditional coverage. At 60 s across 167 addresses
coverage rose from 69.28% to 97.11%, +27.83 points (24.17–31.19).
The three blocks covered 97.47%, 98.08% and 95.26% conditionally on
198, 52 and 591 active windows. Greater coverage can reflect wider
radii. Interpret alongside pinball loss and stratified mean radius.

## Coverage exchanges and spatial cost

The same command reports costs by flight group for the unchanged gateway
center. Gained and lost count paired changes in containment. The volume
ratio divides the sum of cubed conditional radii by the sum of cubed raw
radii on identical windows. It is a geometric diagnostic only. It does
not measure actual traffic conflicts, distinct airspace or alert counts.

|Seconds|Gained|Lost|Volume ratio|MDW climb outside gate, raw to conditional %|
|---:|---:|---:|---:|---:|
|1|0|649|0.028|100 to 99.38|
|2|0|657|0.018|100 to 98.56|
|5|0|665|0.020|100 to 94.97|
|10|0|725|0.042|100 to 92.68|
|20|103|680|0.110|99.48 to 91.02|
|30|281|466|0.518|96.03 to 90.63|
|60|296|227|1.144|92.08 to 90.26|

At 60 s all gains came from the 841 active windows, with 11.04 times
the summed sphere volume. The other 14872 windows accounted for all
losses. The full cohort mean radius declined from 2918.5 to 2653.9 m
despite higher summed volume. MDW climbs outside the gate missed 95%
at five horizons. The subgroup review is exploratory. Airport and phase
labels depend on segment endpoints and serve only for retrospective
evaluation. Do not introduce them as live predictors.

## Aircraft influence within strata

With the fitted radii unchanged, average conditional coverage equally
by address. Separately drop each address from the window-weighted
evaluation. At 60 s among 95 MDW climb addresses outside the gate,
equal weighting gives 86.48%. Removing one address gives a pooled
range of 89.69–90.53%. Even the upper endpoint remains below 95% at
10, 20, 30 and 60 seconds. At 5 seconds the range spans 95%. This
diagnoses concentration of evaluation errors only, without refitting.
The same command provides all strata in the concentration field.

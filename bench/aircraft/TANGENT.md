# Does a past chord represent current velocity?

Use OUTAGE.md and OUTAGE_INPUTS.md for inputs and baseline rows. Then run

    a=bench/aircraft
    set -o pipefail
    node "$a/outage.mjs" "$TRACKS" "$OUT/evidence.gz" 760344576 --tangent | gzip -1 >"$OUT/tangent.gz"
    python3 "$a/score_tangent.py" "$OUT/rows.gz" "$OUT/tangent.gz"
    node --test "$a/outage.test.mjs"
    python3 -m unittest discover -s "$a" -p test_tangent.py

A constant turn averages horizontal velocity over the previous five
seconds. Its chord points along the midpoint tangent and has speed
scaled by sin(u)/u where u is half the signed angle traversed. Rotate
forward by u and invert the scale before the existing turn projection.
Use only the existing 1–6 degree/s gate (|u| ≤ 15 degrees), vertical
extrapolation and ten-second turn cap. Straight forecasts stay identical.
Test both signs on analytic circles. Reject changes to any original
row or target and duplicate origins. This assumes the recent turn
continues and that the estimated rate represents the previous chord.

Chicago day five, previously explored, 50905 origins. Mean 3D errors
in metres per available target. Last column gives the mean of within-address
differences against the original turn predictor and pointwise percentile
intervals resampling addresses 1000 times (seed 421).

|s|Pairs|Velocity|Gateway|Turn|Endpoint tangent|Paired difference (95%)|
|---:|---:|---:|---:|---:|---:|---:|
|1|50078|6.98|6.24|6.90|6.66|−0.22 (−0.25,−0.20)|
|2|49632|9.19|8.27|8.85|8.32|−0.49 (−0.55,−0.43)|
|5|49036|19.37|17.82|17.23|16.30|−0.87 (−0.99,−0.74)|
|10|48653|46.06|43.21|38.65|38.33|−0.40 (−0.58,−0.23)|
|20|47905|131.76|126.18|112.67|112.32|−0.77 (−1.36,−0.28)|
|30|47206|256.07|247.68|225.41|224.50|−1.72 (−2.69,−0.87)|
|60|45219|827.27|810.42|759.53|756.11|−6.08 (−8.67,−3.84)|

At 10 s MDW climb improved 53.90 to 52.21 m, but MDW descent worsened
27.91 to 27.96 and ORD climb and descent worsened by 0.05 and 0.08 m.
Direct-rate gated rows (2596) improved 98.43 to 92.31 but their address
interval includes zero. Geometry-only gated rows (15) worsened 90.14 to
113.40. No tuning or post hoc exclusions. The gateway wins the shortest
two horizons. Correlated time periods and selection of observable targets
limit inference. No claims about operational outages or other recordings.
Codex assisted with design, implementation and evaluation.

# Short-session replication

Use OUTAGE.md and TANGENT.md to build evidence and obtain the November
day-five tangent rows. For each new short Beast stream set P to a fresh
output prefix, A to bench/aircraft, and REF to the private horizontal
receiver reference in decimal degrees. Run from the repository root with
Release tools on PATH. No UTC, height or uncertainty assumptions required.

    set -eo pipefail
    adsb-beast-import "$BEAST" -o "$P.adsbrec" --receiver "$REF"
    adsb-replay "$P.adsbrec" --out "$P.bin"
    python3 "$A/research_tracks.py" "$P.bin" 0 "$P-count.json" | gzip >"$P-tracks.gz"
    "$OUT/evidence" --full <"$BEAST" | gzip >"$P-ev.gz"
    node "$A/outage.mjs" "$P-tracks.gz" "$P-ev.gz" 0 --tangent | gzip >"$P-rows.gz"
    python3 "$A/session_transfer.py" "$NOVEMBER" "$P-rows.gz"
    python3 -m unittest discover -s "$A" -p test_session_transfer.py

Repeat without --receiver as a sensitivity check. The saved transfer
array uses unreferenced RX1, RX2 then referenced RX1, RX2. Input streams
have near-zero relative times. Rebase only the scoring clock to the
existing test half. Fit the first 12 hours of November day five with
unchanged interpolation buffer and address folds. Eight RX1 and three
RX2 scored addresses also occurred in the calibration pool before folding.
No same-address fit per prediction. No change to the five-day default.
Receiver views overlap and are never pooled. Segment selection uses
endpoints, with coverage and availability differences between receivers.

December referenced RX1 had 637 origins and 518 labeled, RX2 410 and
377. Position / velocity / combined F1 was .222/.303/.308 and
.267/.286/.421 respectively. Only ten and five positive windows.
At 60 seconds 428 and 346 targets were available. Gateway / turn /
tangent mean metres were 791.86/747.47/745.94 and 669.68/653.48/657.67.
Both address bootstrap intervals for tangent minus turn include zero.
Conditional gateway pinball loss fell at all seven horizons, at 60 seconds
from 143.6 to 123.2 and 131.4 to 112.1 m. Active coverage increased from
18/24 and 9/11 to all covered. Do not infer guaranteed coverage or safe
live use. Effective sample sizes are small. Codex assisted with this study.

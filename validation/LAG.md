# Time separation among maximum-cardinality matches

Follow SBS_RESIDUALS.md on Linux. Install scipy (tested 1.17.0) in the analysis environment.
Run `python3 validation/lag_assignment.py "$RUN"` and
`python3 -m unittest discover -s validation -p test_lag_assignment.py`.
This experiment uses #67 coordinate eligibility, without a time gate. The historical
scorer and all denominators are unchanged. Use only fully delivered 1x comparisons.
One sparse solve per address, with one private unmatched column per tracker row.
A dummy costs more than the sum of every row's most expensive edge.
With cardinality fixed, each real edge adds one plus absolute lag in ns.
The solver refuses penalty magnitudes outside exact double integer range.
Tests enumerate every graph at 3x3, 4x2 and 2x4 with seeded timestamps and
compare against exhaustive assignment. Check cardinality against #67 independently.

| Chicago prefix | Maximum | Minimum lag among maxima |
|---|---:|---:|
|Matched|184970|184970|
|Mean absolute lag (ms)|6195.43|262.86|
|p95 absolute lag (ms)|47.11|36.80|
|Over 100 ms|7814|620|
|Negative lag|7315|120|

Both give 288 tracker-only rows (211 without any eligible coordinate, 77
with competition) and 3815 SBS-only. Agreement remains 99.845% of 185258
and 97.979% of 188785. Both fail 99.9%. A maximum matching need not
identify the original physical messages. This objective allows negative lags.
The 100 ms context uses #75. Unique nearby blanks change from 182 to 211,
multiple blanks from 43 to 55, competing inputs from 19 to 22, and no blank
from 44 to zero. The associations depend on assignment and are not proof of
a decoder error or of correct fixes. Both saved repair settings had identical
new.bin, frames.jsonl, feed.json and sbs.csv. Results concern those artifacts.
Codex assisted with implementation, analysis and testing.

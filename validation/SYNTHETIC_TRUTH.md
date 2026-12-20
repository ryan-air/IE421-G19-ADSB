# Position error where SBS offers no coordinate

Run python3 validation/truth_residuals.py ROOT on the retained synthetic
layout. ROOT contains truth.csv and comparison/{original,repair} from
the same 1× fixture, SHA-256 9262a1bd92fdd651f93e7fb51bcd409d1cdd1efa3c808951e0bc17a11733564b.
Run python3 -m unittest discover -s validation -p test_truth_residuals.py.

Use #67's unrestricted spatial graph. Isolated rows have no candidate
regardless of assignment. Link changed positions to accepted fixes by
address, nanosecond timestamp and E7 coordinates. Separately link to the
only same-address truth transmission in the preceding 10 ms inclusive,
before looking at spatial error. The simulator writes one truth row per
position transmission, before propagation, jitter and simulated losses
(core/src/sim/synth.cpp). Never reuse a truth row. Report unresolved joins
and horizontal great-circle distance in metres. This diagnostic assumes
the same synthetic run and time base. The simulator is not independent
external truth for receiver hardware or GNSS altitude units.

|Setting|All changes|Isolated TC20/21|Median m|Max m|Other isolated|Max m|
|---|---:|---:|---:|---:|---:|---:|
|Original|24542|849|2.081|3.629|9|0.738|
|Repair|24621|851|2.081|3.629|9|0.738|

All changes had unique transmission joins. All were within the prespecified
10 m diagnostic band, including all 858 original isolated updates. The
other nine were surface TC5/6/7/8 with counts 1/1/6/1. No position was
removed or credited toward the readsb gate. The original maximum remains
23684 of 24542 and 23778, below 99.9% in both directions.

In readsb 3.16.21 at 321931802d89f1695a38f6dfb0a64ba5c1211be4,
net_io.c modesSendSBSOutput maps TC5–8 to MSG,2 and TC9–18 to MSG,3
and returns for TC20–22. The prior type substitution control recovered
849 reports. The new truth comparison uses unchanged input. Neither
experiment establishes correctness for unmatched Chicago reports.
Codex assisted with development and analysis.

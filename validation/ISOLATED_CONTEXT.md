# Are blank reports consistent with isolated tracker changes?

Run python3 validation/isolated_context.py FOLDER on the original 1×
folders from IDENTIFIABILITY.md and SYNTHETIC_TRUTH.md. Test with
python3 -m unittest discover -s validation. Select only changed rows
with no spatial edge to any same-address position. Join to the single
accepted fix at identical address, event time and E7 coordinates, keeping
unresolved counts. Count all same-address same-type MSG,2 or MSG,3
reports within ±100 ms, including populated rows. For single reports
require one decoded position input within ±100 ms of the report. Use
the existing 100 ms convention from sbs_context.py. Separately bound
distinct blank reports available at delays from zero to 100 ms inclusive
via existing maximum matching. No use of blanks in the agreement score.

Chicago, 211 isolated. 175 had mutually unique nonnegative blank neighbors
(99 surface local, 71 surface global, one airborne local, four airborne
global). All neighbors of the other 36 were also blank (26 surface and
10 airborne global fixes). A distinct time-compatible blank report
exists simultaneously for all 211. Other nonisolated inputs may compete
for these reports. No proof of frame identity, decoder correctness or
failure mechanism follows. This analysis does not cover the 77 movable
tracker deficits or the 3815 SBS deficits.

Synthetic, nine local surface fixes had distinct mutually unique blank
reports. The 849 global GNSS fixes had no nearby report, consistent with
the separate TC20–22 output limitation. Codex assisted with the study.

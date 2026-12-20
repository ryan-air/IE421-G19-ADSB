# Can spatial pairs respect stream order?

Run python3 validation/chronology.py FOLDER for a complete 1× comparison
folder with feed.json, new.bin and sbs.csv. Test with python3 -m unittest
discover -s validation. Keep the original address and spatial rules.
Stable sort each address by recording time, preserving input order on ties.
Compute the longest strictly increasing subsequence of candidate SBS
indices, reversing each sorted candidate row so no update is used twice.
Every increasing subsequence describes an ordered assignment and conversely.
For E edges and S reports per address this step uses O(E log(S+1)) time
after indexing and sorting and at most S tails. The program retains the
graph to compare against the existing unrestricted maximum. Check all
4096 three-by-four graphs against independent exhaustive search.

|Input|Tracker|SBS|Maximum|Ordered|Ordered ≤1s|Ordered ≤100ms|
|---|---:|---:|---:|---:|---:|---:|
|Synthetic original|24542|23778|23684|23684|23682|23678|
|Synthetic repair|24621|23778|23761|23761|23759|23755|
|Chicago prefix, either setting|185258|188785|184970|184887|184791|184762|

Of the original synthetic isolated rows 849 had no same-address SBS
position and nine preceded that address's first report. The Chicago split
was 3 absent, 90 before, 117 inside and one after. The Chicago maximum
cannot be realized in this stable order. Ties, clock alignment and report
latency can all affect this diagnostic. No causal attribution or change
to acceptance criteria follows. Codex assisted with analysis and tests.

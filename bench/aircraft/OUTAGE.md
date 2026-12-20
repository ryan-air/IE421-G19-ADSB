# Predicting turn windows and missing observations

Exploratory study on the previously examined fifth day of the #68 Chicago recording.
No fit or aircraft lookup. Keep whole flights in day five. Terminal selection uses
endpoint geometry, so this evaluates an already selected cohort. A held-out day
from the same recording cannot establish independent session generalization.

Use Linux with the project Release library, Node 24, NumPy and Python 3.12.
Use the same Beast file and start time as RESULTS.md. Use the private gzipped
research_tracks.py JSONL with id, group, icao, start, end and timestamped
lat/lon/altitude points (NACp optional). Keep all output outside Git.

```bash
set -eo pipefail
a=bench/aircraft
g++ -std=c++20 -O3 -Icore/include "$a/evidence.cpp" core/build/release/libadsb_core.a -pthread -o "$OUT/evidence"
"$OUT/evidence" <"$BEAST" | gzip -1 >"$OUT/evidence.gz"
node "$a/outage.mjs" "$TRACKS" "$OUT/evidence.gz" 760344576 | gzip -1 >"$OUT/rows.gz"
python3 "$a/score_outage.py" "$OUT/rows.gz" >"$OUT/score.json"
node --test "$a/outage.test.mjs"
python3 -m unittest discover -s "$a" -p test_outage.py
```

Use a 10 s minimum stride after 20 s of history. Restart after a 3 s gap.
Use the last 60 s at most. Age limits are 3 s for DF17 TC19 ground track
and 10 s for TC29 selected heading. Estimate turn rate from two 5 s
chords or two TC19 measurements at their actual timestamps, falling back
to chords when unavailable. Alert at 1 degree/s. Combined adds a change
of at least 15 degrees between heading selections queried 10 s apart.
A change does not establish an ATC instruction. No magnetic/true subtraction.
The reference is a future geometric proxy, absolute bearing change >=15
degrees between chords [0,5] and [10,15] seconds. Interpolate endpoints
only over gaps <=3 s. A missing label is excluded and counted. False
windows per sampled hour scales the negative alert count by 360 / labeled
windows. This is not an operational alarm rate or independent onset time.

Outage arrays give 3D endpoint error in metres for hold, five-second
constant velocity, gateway Kalman and turn continuation, followed by
the gateway 95% radius. Query exact prediction times from 20 s and 60 s
cones (different time steps). The constant-turn variant rotates the
five-second mean velocity for up to ten seconds then coasts. Above
6 degrees/s or below threshold use constant velocity. Compare identical
endpoints per horizon. No actual radio loss or physical position truth
is inferred. The 1,000 paired resamples weight each address once and
are descriptive, with no correction for multiple horizons.

## Chicago pilot

50,905 origins across 1,256 segments and 764 addresses. Of 46,107 labeled
windows, 45,811 had paired TC19 and 29,682 had usable selected-heading
comparisons. Position, velocity and combined F1 were 0.425, 0.479, 0.490.
Adding selected heading raised recall from 0.630 to 0.739 but increased
false positive windows from 1,563 to 1,998. The controlled turn test
detects the first alert 10 s after onset. Real onset timing remains unknown.

| Gap s | n | Coast mean | Gateway mean | Turn mean | Turn minus gateway, equal-address 95% interval |
|---:|---:|---:|---:|---:|---:|
|1|50078|6.98|6.24|6.90|0.63 to 0.72|
|2|49632|9.19|8.27|8.85|0.56 to 0.68|
|5|49036|19.37|17.82|17.23|-0.60 to -0.27|
|10|48653|46.06|43.21|38.65|-4.98 to -3.64|
|20|47905|131.76|126.18|112.67|-15.29 to -11.40|
|30|47206|256.07|247.68|225.41|-27.12 to -20.14|
|60|45219|827.27|810.42|759.53|-68.88 to -49.66|

Gateway performs better at 1–2 s. No live changes proposed. Reuse the
project Beast importer, decoder and gateway cone. Codex assisted with
implementation, testing and analysis.

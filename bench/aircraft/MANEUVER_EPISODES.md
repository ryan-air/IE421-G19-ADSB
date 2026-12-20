# Dense maneuver proxy runs

From bench/aircraft use the same frozen detector, inputs and 15-second proxy as SESSION_TRANSFER.md. No fitting. Python 3.12 and NumPy, Node 24.

    set -o pipefail
    node outage.mjs "$TRACKS" "$EVIDENCE" 760344576 --labels | python3 -B episode_holdout.py
    python3 -B maneuver_episodes.py "$DENSE1" "$DENSE2"
    node --test outage.test.mjs
    python3 -B -m unittest test_maneuver_episodes

The November later half excludes the first 60 seconds and final 18 seconds for history and target interpolation. December uses the entire dense exports of SYNCHRONIZED.md separately. Count contiguous true future-turn labels per segment, breaking at missing labels or observation gaps over three seconds. Count each covered run once. Count rising alerts separately, including active starts after gaps or at the observation boundary. A missing label does not reset an alert. No imputation or credit for unknown onsets. The one-second alternative tests sensitivity to fragmentation.

|Stream|Labeled / eligible|Positive addresses|Runs|Covered position / velocity / combined|Negative onsets velocity / combined|
|---|---:|---:|---:|---:|---:|
|November later half|252757 / 269485|131|280|199 / 215 / 245|832 / 889|
|December RX1|8372 / 9789|10|17|10 / 10 / 14|17 / 18|
|December RX2|6666 / 7021|4|5|2 / 2 / 4|9 / 10|

November TC19 with position fallback raised coverage from 71.1% to 76.8%. Adding TC29 raised it to 87.5% but positive onsets fell from 201 to 196, and unknown onsets rose from 31 to 39. A persistent alert can overlap a positive run even when it began on a negative window. At one second, November fragmented into 1150 runs with 704 / 768 / 914 covered and December into 27 and 9. These are proxy runs, not independent physical maneuvers. Previous inspection, incomplete reception and common traffic limit generalization. No detector changes recommended. Codex assisted with methods, tests and analysis.

## First observed positive window

Pipe the same November label command to python3 -B first_proxy.py --later. Run python3 -B first_proxy.py "$DENSE1" "$DENSE2" and python3 -B -m unittest test_first_proxy. Rule order is position, velocity, combined.

Require a preceding labeled negative within three seconds to distinguish an observed transition from a run first seen after missing evidence. Report censored cases separately. This endpoint supplements the original coverage score. November had 88 censored and 192 observed transitions. Active alerts at the first positive window numbered 12, 11 and 56. Of the combined 56, 42 were already active at the preceding observation. Equal-address combined minus velocity coverage at onset increased 22.74 percentage points across 107 addresses (descriptive 95% address bootstrap interval 16.12 to 29.60). The combined rule includes every velocity alert by construction. This measures added coverage without pricing false alerts. December had 7/17 and 1/5 censored. Combined alerts were active on 5/10 and 2/4 observed transitions, all already active. Neither baseline was active there. This does not determine lead time to a physical turn or demonstrate that a selection caused a maneuver.

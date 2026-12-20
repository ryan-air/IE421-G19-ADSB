# December 9 frozen replication

Before scoring, retain the supplied half-open 12 MHz tick split for both receivers. Development [0,28750000000), validation [31250000000,43750000000), final [46250000000,61502610560). Drop guard regions, reset all trackers and evidence, preserve same relative time across receivers by subtracting the common split start. Do not train or tune on December. Use the provisional shared horizontal reference only, no repairs.

### November trained holdout models

Rebuilt November from the quality-bearing update feed. Fold by address modulo four, excluding each test fold from November training and calibration. Artificially shifting each December segment onto the day-five test axis is for split assignment only. Separate segment IDs, no cross-boundary histories. No procedure geometries used. November day-five Kalman means reproduce 208.58, 681.44 and 2321.40 m on 23900, 22282 and 19868 windows. The following secondary transfer analysis uses fixed model code, separate eligibility from dense outage scoring, and no December fitting.

|Seconds / receiver|Windows / addresses|Kalman m|History m|Hybrid m|With NACp m|Hybrid 95% coverage|95% CI hybrid minus Kalman m|
|---|---|---|---|---|---|---|---|
|30 RX1|495 / 71|582|520|582|581|78.0%|0 to 0|
|30 RX2|328 / 30|673|612|673|673|73.5%|0 to 0|
|60 RX1|385 / 65|1470|1350|1335|1319|87.3%|−245 to −55|
|60 RX2|290 / 28|1672|1483|1470|1466|87.2%|−210 to −83|
|120 RX1|241 / 41|3579|3505|2906|2892|91.3%|−783 to −10|
|120 RX2|228 / 24|4510|4067|3218|3215|89.9%|−1446 to −622|

Means weight windows. Intervals bootstrap paired address means 2000 times, conditional on one session, without multiplicity correction. Small NACp differences are descriptive. November hybrid 95% coverage was 94.7–94.8%. Recalibration requires fresh external data before deployment.


See SESSION_TRANSFER.md for the baseline and PATH_COVERAGE.md for path scoring. These retrospective results share the same two receiver clocks and do not establish calibration on future sessions.

## Reproduction

From a private Linux working directory set A to the absolute bench/aircraft directory, NOV to the November feed gzip, T to the release tools directory and export RECEIVER as latitude,longitude. Build ./evidence as in OUTAGE.md. Supply run/{0,1,2}rx{1,2}.beast using the split above. Use Python with NumPy and Node 24. Keep all outputs private.

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1
for p in run/{0,1,2}rx{1,2}; do python3 "$A/replay_partition.py" "$p" "$T" ./evidence; done
python3 "$A/research_tracks.py" "$NOV" 414744576184333 nov-count.json | gzip -1 >november.gz
echo '{"ORD":{"arrivals":{},"ends":[]},"MDW":{"arrivals":{},"ends":[]}}' >empty.json
python3 "$A/dec_history.py" stream november.gz run/?rx?-tracks.gz 2>segments.json | node "$A/research_windows.mjs" 414744576184333 empty.json stats.json | gzip -1 >windows.gz
python3 "$A/dec_history.py" windows.gz segments.json >history.json
```

OpenAI Codex assisted with implementation, testing and analysis.

# Coverage at all seven sampled times

Use Python with NumPy and the original SESSION_TRANSFER inputs, including the two December streams of at least 1171 seconds. From bench/aircraft run

    python3 -B -m unittest test_path_coverage
    python3 -B path_coverage.py "$NOV_TANGENT" "$RX1_ROWS" "$RX2_ROWS"

On November day five, use hours 0–6 for error scales and 6–12 for multipliers. Test hours 12–24 and separately each December recording. Exclude first 60 and final 63 seconds of each partition. Require all seven targets (1, 2, 5, 10, 20, 30, 60 s). Complete paths were 13460/16733 and 13199/16313 in the first two partitions. Rotate test address residue f modulo four, calibration f+1 and scales f+2 and f+3, modulo four. Reject segment overlap.

Use 95th order-statistic radii per horizon and active-turn group with OUTAGE_RADII pooling rules. Normalize the next partition's errors by these scales and take the same quantile separately per horizon or over the maximum within each path. Compare against the unmodified gateway at identical origins. No change in predicted centers. Repeated observations preclude an exchangeability guarantee. Seven samples do not establish coverage between them.

|Evaluation|Complete / eligible|Raw hits|Marginal hits|Joint hits|Mean 60 s radius raw / marginal / joint (m)|
|---|---:|---:|---:|---:|---|
|November|14303/17652|13569|12496|13747|2925 / 2657 / 4081|
|RX1|321/594|310|262|311|2932 / 2574 / 3935|
|RX2|314/377|308|260|300|2949 / 2507 / 3899|

Separate marginal calibration missed the 95% path target in every cohort. Joint coverage reached 96.1%, 96.9% and 95.5%, at substantial width cost. In November active turns the joint mean final radius was 9646 m and 791/792 paths were covered. RX2 had fewer joint hits than raw despite wider radii on average. Complete paths overrepresent reception continuity. Previously inspected data, small receiver samples and correlated origins make this exploratory. Codex assisted with design, implementation and analysis.

## Turn-specific multiplier sensitivity

After observing large active radii, split calibration maxima by the same origin-only turn gate, retaining the pooled maximum below 100 paths or ten addresses per group. All original summary fields reproduced exactly. This follow-up is retrospective. It cannot count as a new test set.

|Cohort|Conditional hits / total|Mean final radius (m)|Active hits / total|Active mean final radius (m)|
|---|---:|---:|---:|---:|
|November|13739/14303|3996|757/792|7132|
|RX1|312/321|3903|12/13|7163|
|RX2|301/314|3897|7/7|7129|

The November active radius fell 26.1% relative to pooled joint calibration, losing 34 covered paths. Active RX1 coverage fell below 95%. Do not adopt without independent replication and a decision on the operational cost of width and misses.

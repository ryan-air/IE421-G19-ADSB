# Receiver sensitivity of the sampled forecast cohort

Run from bench/aircraft with the original synchronized session-relative clocks and receiver-referenced output described in SESSION_TRANSFER.md.

    python3 -B -m unittest test_matched_origins test_paired_turns
    python3 -B matched_origins.py "$RX1_ROWS" "$RX2_ROWS"

Within address, require spacing strictly greater than twice the tolerance in both streams so every eligible match is unique. Reject a cadence violation. Match before checking group, label or target availability. Sorting and binary search take O(n log n) time and O(n) space. The 5 microsecond comparison reflects 12 nominal samples. Time proximity alone does not prove packet identity. One second is an exploratory sensitivity, independent of SBS scoring.

|Tolerance|Pairs from 637 and 410 origins|Same group|Addresses|Both labels|Both 60 s targets from 428 and 346|
|---|---:|---:|---:|---:|---:|
|5 µs|11|11|5|5|4|
|1 s|34|34|8|24|17|

All common labels and all three alert rules were negative on labeled pairs. Recall is undefined. The one-second subset has six addresses with paired 60 s targets. Equal-address turn minus gateway mean errors were +70.58 m on RX1 and +0.38 m on RX2. Only two addresses remain at the tighter tolerance (+4.74 and −24.66 m). No bootstrap intervals under ten addresses. Sparse common targets and different histories preclude a receiver ranking. Sampling starts separately on each track, so low overlap here does not imply low packet overlap. Future comparisons should explicitly synchronize forecast origins before feature extraction.

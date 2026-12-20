# DF18 global surface path

The original whole-session spatial isolation test found 37 and 6 isolated global surface changes. All were DF18 before 564 s. Follow-up tests are conditioned on those observations. Keep original labels from the full SBS comparison.

Use clean readsb 3219318, separate processes as in CONTINUOUS.md, original imports and feeder order, a fresh clock and an active SBS probe. Limit feeder records to rx_ns < 570000000000 before computing its metadata. For a disposable build, print one whitespace-delimited line to stderr per probe only when mm->msgtype == 18. Log tag, integer mm->timestamp and the following two integers immediately before these original lines.

|File and line|Tag|Fields|
|---|---|---|
|track.c 1968 and 1989|INPUT and REJECT respectively|mm->source and current validity source for the matching CPR parity|
|track.c 1349|GLOBAL|location_result and a->position_valid.source|
|track.c 1401|LOCAL|location_result and a->position_valid.source|
|net_io.c 3807|OUTPUT|mm->cpr_decoded and mm->sbs_pos_valid|

    python3 -B validation/surface_path.py "$FOLDER" "$TRACE" "$PREFIX_META"
    python3 -B -m unittest discover -s validation

Match accepted events by recording time and payload then unique 48-bit tick. Missing or ambiguous output never counts as blank. Preserve outside-prefix observations separately. At 1× RX1 sent 187283 records and RX2 sent 126799. All 43 isolated changes returned −2 from global CPR with prior source 9 (ADS-R), and both validity flags zero at SBS output. Other in-prefix global surface cases had 2263 and 493 populated outputs and ten and one analogous blanks. Outside or missing counts were 555 and 111. Source rank alone does not explain this failure. A −2 result can originate from multiple checks. No denominator or decoder policy was changed. Codex assisted with tracing and verification.

## Distinguish speed from other failures

Repeat the same prefix with two additional DF18 probes in track.c. Immediately before original line 760 log LIMIT with distance and range converted to centimetres using (int)fmax(-100,fmin(2100000000,value*100)). Before original line 880 inside the failed global speed check log SPEED with mm->source and a->position_valid.source. An initial probe was stopped before analysis because unbounded integer conversion could overflow. Only the bounded trace is used. Rerun the same command. Require a unique global −2, explicit speed failure, measured distance above the limit and a blank output. Never infer the cause from −2 alone.

All 37 and 6 isolated cases met all four conditions. Excess distances in metres (min / median / max) were 0.82 / 39.52 / 110.82 and 0.71 / 19.78 / 39.52. Ten and one additional rejections were outside the isolated subset. Original output counts reproduced. readsb uses a dynamic allowance in speed_check. The project track_engine.hpp uses 200 kt plus 0.5 NM slack between surface positions by default. The two systems can use different previous fixes and timestamps. Substituting one threshold into the other would not establish correctness. This is evidence of a policy difference, not independent position truth.

## Local path shape

Run python3 -B validation/surface_reversal.py "$FULL1" "$FULL2". Measure half the excess length of the path through each accepted global DF18 surface point over the chord between its immediate accepted same-address surface neighbors. This is an exploratory detour statistic, not displacement error. A straight constant-direction path has zero detour even if implausibly fast. A complete reversal measures the outward leg. Include unchanged fixes. Report missing neighbors and three adjacent-gap limits.

With neighbors within 10 seconds on both sides, 36/37 isolated RX1 and 6/6 isolated RX2 cases were eligible. Median detours were 0.37 m and 4.11 m. One case per receiver exceeded 10 m, versus 1/2790 and 2/546 other eligible fixes. At three seconds the isolated counts were 1/35 and 1/4, at thirty seconds 1/36 and 1/6. The exploratory 10 m threshold has no acceptance role. Neighbor errors can be correlated and the receivers can observe the same reversal. Future positions cannot gate live tracking. These results do not justify treating every speed rejection as a bad fix.

## Pairing sensitivity

Run python3 -B validation/paired_detours.py "$FULL1" "$FULL2". Require identical payloads within five microseconds and global acceptance on both sides. Reject ambiguous joins. Report both directions, with missing brackets labeled None on the counterpart. The rest category includes small and unavailable detours.

602 common global surface DF18 events matched exactly at E7 resolution. Four were spatially isolated on both sides, one only on RX1 and two only on RX2. Thus the 43 isolated observations represent 39 distinct events under this pairing rule. The large isolated RX1 detour lacked a common global counterpart. The large isolated RX2 detour had the same point on RX1 but a smaller detour. Neither large isolated detour was independently reproduced as large. Shared payloads and different neighbors preclude a conclusion about absolute error.

## CPR cache reset within one observation

In December 9 cold 90 s development traces, one of five isolated DF18 global surface changes per receiver had two INPUT stages despite unique feeder ticks. Retain ambiguous classification without extra evidence. In the disposable readsb 3219318 build above, also instrument track.c immediately before original line 4073 inside position_bad, using the same DF18 filter and tick, tag RESEED and integers a->cpr_even_valid.source and a->cpr_odd_valid.source. Run another fresh SBS-connected replay of the first 12 s (rx_ns below 12000000000), keeping original isolation labels and using the matching feeder metadata. Use surface_path.py as before.

The trace follows trackUpdateFromMessage at 2504 then 2875. When position reliability drops below threshold, position_bad clears both CPR sources and calls accept_cpr on this same observation. Require ordered INPUT, LIMIT, SPEED, GLOBAL, RESEED, INPUT, OUTPUT with explicit reset, unchanged source, measured excess, global rejection and blank output. Otherwise keep reset traces ambiguous. The direct probe confirms four ordinary exceedances plus one reset per receiver among the five isolated changes. Reset cases exceeded the thresholds by 52.40 and 45.62 m. These are recorded replays, not proven correct positions. Historical 90 s classifications without the probe remain byte-identical. Combined with the local reference trace, these follow-ups explain 46/46 and 30/30 isolated changes, not every unmatched position. No change to the historical 99.9% target or denominators. Codex assisted.

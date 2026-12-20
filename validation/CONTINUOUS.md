# Continuous paired session agreement

Reproduce JOINT_REPORTS.md without start or length restrictions. Use the same provisional horizontal location for each Beast import and readsb (3219318), separate loopback ports, no repairs and one fresh process per receiver. With the folder layout of ISOLATED_CONTEXT.md, run from the checkout root for each complete stream.

    python3 -B -m unittest discover -s validation
    for m in position_audit identifiability chronology isolated_context joint_reports
    do
        python3 -B "validation/$m.py" "$FOLDER" > "$FOLDER/$m.json" || exit 1
    done
    python3 -B validation/agreement_bounds.py "$FOLDER/position_audit.json" "$FOLDER/identifiability.json"

Use all decoded input frames for isolated_context. The accepted-only stream suffices for the joint and position audits. Compare only outputs of the same run. Totals alone cannot establish common provenance. Wall scheduling and SBS batching can affect timing diagnostics. Codex assisted with implementation and analysis.

|Metric|RX1|RX2|
|---|---:|---:|
|Frames sent at 1×|374015/374015|261427/261427|
|Peak feeder lateness ms|44.507|44.489|
|Tracker changes / populated SBS|46740 / 47895|30931 / 31115|
|Historical matches|46535|30860|
|Tracker / SBS percent|99.5614 / 97.1605|99.7705 / 99.1805|
|Spatial maximum|46538|30860|
|Ordered maximum|46530|30857|
|Required for both ≥99.9%|47848|31084|
|Accepted including unchanged|48123|31199|
|Additional distinct compatible blanks, surface / airborne|222 / 6|80 / 4|

Both fail. For either denominator N the unmatched count partitions exactly into N minus smaller count, smaller count minus spatial maximum, and maximum minus first fit. Even matching every change would leave the joint target short by 1108 and 153 matches. Reassignment recovers only three and zero. These are count bounds, not causal classifications.

All populated reports could be assigned to distinct accepted fixes while assigning every remaining fix to a distinct compatible blank. All 1383 and 268 unchanged fixes were surface. Of 166 and 63 spatially isolated changes, 134 and 63 had mutually unique nonnegative blank neighbors within 100 ms. The other 32 had multiple blank neighbors. No coordinate is validated by a blank. The extra airborne cases warrant tracker-level tracing. The receivers share one short observation window and exported AP filtering. Neither wall-clock alignment nor receiver agreement supplies absolute truth.

## Airborne transition sensitivity

Replay the same referenced import with --no-expired-reference. Separately import the same raw stream without the horizontal reference, replay normally, keep the receiver ID and clock unchanged.

    python3 -B validation/transition_context.py "$FOLDER" "$NO_EXPIRED_BIN" "$NO_REFERENCE_BIN"

Use the same recording and replay build throughout. Controls count exact retention of isolated changes by numeric address, event time and E7 pair. Supply accepted frames in event order. A run ends at the next surface or global fix. A gap measures accepted positions only. It need not indicate radio silence or expiry. Both streams joined every isolated change.

All ten isolated airborne changes across receiver views were local DF17 TC11. RX1 had four after a 170.182 s gap and two after 87.770 s, with first global fixes 5.018 and 24.200 s after local acquisition. RX2 had four after 268.936 s with first global after 4.760 s. Each prior fix was surface. Disabling expired references retained four of six and zero of four respectively. Removing receiver location retained none. This implicates reference history but does not establish why readsb emitted blanks, confirm coordinates or imply ten independent events. readsb track.c uses seenPosReliable and localCPR_allow_ac_rel for relative decoding. Confirm internal state before attributing a cause. Do not suppress these changes to improve agreement.

## Internal reference trace

Use a disposable readsb 3219318 build (3.16.21), retaining the original separately. Immediately after the doLocalCPR call inside track.c insert this observational statement and rebuild with the original flags.

    fprintf(stderr,"LOCAL %lld %d %d %lld %d %d\n",(long long)mm->timestamp,location_result,(int)a->localCPR_allow_ac_rel,(long long)(mm->sysTimestamp-a->seenPosReliable),(int)Modes.maxRange,(int)Modes.userLocationRef);

Run each referenced recording again at 1× via bench/legacy/feeder.py against separate fresh loopback processes at default range. Capture stderr and the new feeder metadata separately. Keep the original SBS comparison intact.

    python3 -B validation/local_decisions.py "$FOLDER" "$LOG" "$META"

Join isolated DF17 barometric local changes to input by nanosecond and payload, then to the trace by unique 48-bit radio tick. Inspect ambiguous and missing counts. Both replays sent every record, peak lateness 63.11 and 35.54 ms. All six and four cases joined uniquely. All returned −1, aircraft-relative permission false, receiver location present, maximum range 833400 m. In doLocalCPR (track.c 907–951), permission and recent reliable position are required for aircraft-relative decoding. Range at or above 360 NM prevents the airborne receiver fallback. At the observed 450 NM neither reference qualified. net_io.c 3807 requires decoded or SBS position validity for coordinates. This independently reproduces a mechanism consistent with the original blanks. The diagnostic replay is separate and does not prove identical wall timing or absolute accuracy. No change to source eligibility, maximum range or the historical gate.

## Subsequent motion evidence

    set -o pipefail
    adsb-decode "$FOLDER/t.adsbrec" | python3 -B validation/anchor_motion.py "$FOLDER"

For each isolated DF17 local barometric airborne change, take the next DF17 global anchor within 30 seconds, censoring at surface re-entry or stream end. Compute short-distance spherical east and north displacement using mean latitude. Integrate observed TC19 subtype 1/2 speed and course piecewise forward over the same interval, requiring coverage from the start and at most three seconds of age throughout. Future evidence is used only for retrospective diagnostics.

All ten had a subsequent anchor, 1.06–24.20 seconds later. Chord speeds were 146.5–203.4 kt. Only one RX1 and four RX2 intervals had sufficient velocity support, with residuals 2.69 m and 5.26–21.42 m respectively. Other intervals retain distance and elapsed time but no residual. Shared CPR inputs, velocity latency, quantization and correlated observations prevent interpreting these as absolute errors. The data do not justify dropping the ten changes.

## Controls

The same local_decisions command now partitions by local versus global and isolated change versus all remaining accepted fixes. Every remaining local barometric DF17 fix (684 and 480) had an aircraft-relative success. All isolated local surface changes (123 and 53) had neither reference, as did 48/342 and 19/81 other local surface fixes. Surface local fallback requires an aircraft reference regardless of receiver range. The absence of a local trace on a global event is expected and cannot diagnose the global branch. Investigate separately. Counts refer to acceptance on the project side and the return from doLocalCPR on the reference side. They cannot establish final readsb acceptance after downstream checks.

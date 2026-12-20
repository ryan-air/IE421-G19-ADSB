# Compare forecasts at shared observation times

Follow SESSION_TRANSFER.md with the same relative clock for both receivers. Replace --tangent by --dense when producing each rows file. Run from bench/aircraft.

    node --test outage.test.mjs
    python3 -B -m unittest test_synchronized test_matched_origins
    python3 -B synchronized.py "$DENSE1" "$DENSE2"

Generate every eligible origin with the existing history and forecast rules. Pair by address within 5 microseconds as in MATCHED_ORIGINS.md. Retain the earliest available pair then require ten seconds on both clocks before the next. Reject ambiguous input cadence. Neither future labels nor errors determine the schedule. Compare only common groups and report common target counts separately. This is an offline sensitivity analysis conditioned on reception, not a live policy. Dense row storage is linear in eligible observations.

On December RX1 and RX2 the dense inputs contained 9789 and 7021 rows. Compared with independent scheduling at the same tolerance, synchronized pairs increased from 11 to 223 across 13 addresses. Joint labels rose from 5 to 180 and common 60 s targets from 4 to 155. The fixed ten-second separation does not eliminate overlapping futures.

Labels and alerts agreed across receivers. One positive proxy was detected by all rules. Position and velocity had four false alerts each, adding selected heading increased this to six. One event cannot establish recall. Equal-address 60 s turn minus gateway error was +9.33 m on RX1 and +0.49 m on RX2 across 12 addresses. The descriptive 95% address bootstrap intervals spanned zero (−62.58 to 103.50 m and −66.49 to 84.27 m). No evidence here supports replacing the gateway. Reception and shared traffic still limit inference. Codex assisted with implementation and evaluation.

## Timing sensitivity

Run python3 -B schedule_sensitivity.py "$DENSE1" "$DENSE2". Delay the first common eligible pair independently per address by zero through nine seconds at one-second increments. Keep subsequent spacing and eligibility fixed. These schedules overlap and are never pooled. All ten schedules had matching labels and alerts across receivers. Only delays zero and one second observed a positive label. Selected heading added two or three false alerts on each schedule. The 60 s address-mean contrast changed sign, ranging from −25.5 to +9.3 m and −29.6 to +4.0 m respectively. These ranges describe sampling sensitivity, not confidence bounds or an optimized schedule.

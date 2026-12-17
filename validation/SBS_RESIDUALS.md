# Where the unmatched SBS reports went

Use the same Linux or WSL2 environment, Python 3.12, readsb 3.16.21 and RUN directory as bench/aircraft/DIAGNOSTICS.md. Use a fully sent 1x replay. Keep the original sbs.csv, new.bin, frames.jsonl and feed.json together. No raw data accompanies this report.

```bash
python3 -m unittest discover -s validation -p test_trace_residuals.py
python3 -m unittest discover -s validation -p test_sbs_context.py
python3 bench/aircraft/assignment.py "$RUN" --unrestricted
python3 validation/position_audit.py "$RUN"
python3 validation/trace_residuals.py "$RUN"
python3 validation/sbs_context.py "$RUN"
```

## Fixed acceptance comparison

The Chicago prefix contains 1,414,259 frames, about 50 minutes. Coordinates require an absolute difference strictly below 0.00002 degrees per axis. On 185,258 changed positions and 188,785 SBS positions, reference first-fit matched 184,956, the independent baseline 184,954 and maximum-cardinality matching 184,970. The latter reaches 99.845% and 97.979%. Neither reaches the required 99.9%. This gate does not change in any experiment below.

## Following report occurrences

For each address, label each changed fix with the SBS ordinal it consumed. Separately assign all accepted fixes to same-address, same-surface/airborne-type reports within one second, nearest eligible first, breaking ties in input order. Starting at each SBS ordinal left unmatched by the original first-fit comparison, follow its timed fix. If that fix was emitted, follow its earlier assignment to the next report. The two one-to-one assignments make these alternating paths disjoint. Equal rows retain separate ordinals.

Of 3,829 initially unmatched reports, 1,629 led directly to an unchanged fix and 2,200 reached one after reassignment. No emitted position lacked a fix. The older 1,784 count independently searched a residual pool and did not reserve rows used by the full timed assignment. The paths explain a feasible reconciliation of report counts. They cannot establish unique transmitter-to-report identities.

## Sensitivity to ordering

All comparisons below use the separate 189,352 accepted fixes, including unchanged observations. They are exploratory. The measured offset includes receiver buffering and scheduling. Changing pairing order cannot change actual pipeline latency.

| Query order | Matches | Negative offsets | Absolute offset above 100 ms | Mean absolute ms | p95 absolute ms |
|---|---:|---:|---:|---:|---:|
| Accepted fixes first | 188785 | 0 | 141 | 16.095 | 36.434 |
| SBS first, nearest on either side | 188781 | 34 | 5 | 15.664 | 36.333 |
| SBS earliest first, causal | 188781 | 0 | 5 | 15.664 | 36.333 |
| SBS latest first, causal | 188785 | 0 | 5 | 15.663 | 36.328 |

Causal comparisons choose the latest available input at or before a report, within one second. They assume ordered inputs. Greedy ordering is not guaranteed optimal. The final row was chosen after inspecting this sample and requires replication. Mean and p95 describe matched rows only. Each of the middle rows loses four matches.

For the original assignment, 53 extra fixes had no blank SBS neighbor within 100 ms. All 53 had an eligible populated row nearby already used elsewhere. With latest-first causal assignment, 467 of 567 extras had a unique nearby blank SBS row, 56 had multiple blank rows, 43 had competing frames, and one was TC22. A unique neighbor requires a single blank row in the time window and only one same-type input near that blank row. The reference's modesSendSBSOutput in [net_io.c](https://github.com/wiedehopf/readsb/blob/v3.16.21/net_io.c) sends position types 5–8 and 9–18 and may leave coordinates blank. A nearby blank row is circumstantial evidence. It cannot distinguish an incorrect track fix from a reference rejection.

The ten-second bracket diagnostic uses a linear interpolation of surrounding same-type SBS positions on both sides of an extra fix under the original assignment. It is specific to local Chicago distances. Zero of 180 local fixes had both neighbors. Of 387 global fixes, 334 did. Missing brackets are reported and excluded only from offset summaries. No absolute accuracy or reliability fraction can be inferred.

Codex assisted with implementation, testing and analysis. Original project parsers and scoring rules remain the baseline.

# Offline decoder and position diagnostics

Use Linux or WSL2, Python 3.12, Node 22+, the Release tools and the legacy benchmark image from bench/legacy/README.md (readsb 3.16.21). From the repository root set REC to an absolute adsbrec path, RECEIVER to latitude,longitude and PRIVATE to an existing private directory. Keep recordings and output directories outside version control. Use the same fix setting throughout. Example without repair follows.

```bash
python3 -m unittest discover -s bench/aircraft
node --test bench/aircraft/*.test.mjs
REC="$REC" RECEIVER="$RECEIVER" FIX=0 bash bench/legacy/compare-positions.sh
# Set RUN to the resulting positions directory containing new.bin, feed.json and sbs.csv.
core/build/release/tools/adsb-decode "$REC" -o "$RUN/frames.jsonl"
python3 bench/aircraft/fields.py "$RUN/frames.jsonl"
python3 bench/aircraft/repair_compare.py
python3 bench/aircraft/assignment.py "$RUN" --unrestricted
python3 bench/aircraft/assignment.py "$RUN"
python3 validation/position_audit.py "$RUN"
python3 bench/aircraft/gnss.py "$RUN"
python3 bench/aircraft/wire_compare.py "$RUN/new.bin"
```

With FIX=1 also supply --fix to adsb-decode. Capture SBS at 1x. Keep each run separate. The field checks compare emitted values on selected clean DF17/18 and decoder-labeled BDS frames. Packed extraction adds TC29 fields over the baseline. Agreement on present fields cannot detect every omission or verify BDS inference. The single-frame repair experiment compares trial flips with syndrome lookup outside the live path. Neither experiment establishes safe repair of arbitrary errors. DF19 payloads remain opaque.

The unrestricted comparison uses the legacy tolerance (strictly below 0.00002 degrees per axis) and all reports. Compare repository matching with first eligible and augmenting paths. The latter maximizes cardinality, without minimizing time difference. Dense repeats can be expensive. The default adds a one-second bound as a sensitivity analysis. The shared report index supports diagnostic matching without changing the legacy scorer. Require at least 99.9% in both directions. The accepted-fix reconciliation separately includes unchanged CPR fixes and cannot replace this gate.

## Synthetic GNSS control

Use a synthetic RUN with the exact original generator recording at RUN/t.adsbrec and its corresponding decoder output. Preserve it before the next replay.

```bash
python3 bench/aircraft/gnss.py "$RUN" --make-control "$PRIVATE/control.adsbrec"
REC="$PRIVATE/control.adsbrec" RECEIVER=40.0392,-88.2781 FIX=0 bash bench/legacy/compare-positions.sh
# Set CONTROL_RUN to the new positions directory.
python3 bench/aircraft/gnss.py "$RUN" --control-reference "$CONTROL_RUN"
```

Only the DF17 GNSS type code and required parity/checksum change. In the test, 861 Q-bit frames produced 849 positions from 11 addresses with no corresponding SBS positions. The control recovered all 849. This isolates a reference output effect in this configuration. It neither verifies physical heights nor explains every real mismatch. Never score the control as the original.

Codex assisted with code, tests, analysis and writing. The existing recording parser, field utilities, legacy scorer, generated codecs and C++ tools are project contributions.

### Address namespaces and replay eligibility

Run both commands on the same fully delivered 1× comparison.

    python3 bench/aircraft/assignment.py "$RUN" --unrestricted
    python3 bench/aircraft/assignment.py "$RUN" --unrestricted --namespace-aware

The first preserves historical numeric-address matching. The second
pairs a tilde-prefixed SBS address only with a non-ICAO update (flag 4).
Both retain every position in the denominators. This diagnostic separates
address classes, not individual aircraft reusing the same address. The
Chicago prefix gave 184970 maximum matches in both modes on 185258
tracker and 188785 SBS positions. Neither meets 99.9% in both directions.
The accepted-fix trace remains historical and requires a fully sent 1× run.

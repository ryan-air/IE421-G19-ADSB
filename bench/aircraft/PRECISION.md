# Parked aircraft precision preview

Use Python 3.12 from the repository root. The numeric analysis needs only the standard library and the existing generated Python codec. Install matplotlib in a local virtual environment for the plot. INPUT is the length-prefixed v1 output from adsb-replay --out, plain or gzip. Set PRIVATE to an existing private directory for the results.

```bash
python3 -m unittest discover -s bench/aircraft -p test_precision.py
python3 bench/aircraft/precision.py "$INPUT" > "$PRIVATE/precision.json"
python3 bench/aircraft/precision.py "$INPUT" --zero-uncapped > "$PRIVATE/sensitivity.json"
python3 bench/aircraft/parked.py "$INPUT" "$PRIVATE/scatter"
```

The last command creates scatter.png and scatter.json. It weights position changes equally, measuring from a shared interval median. The numeric analysis instead centers each NACp group separately. It requires ten observations per group per interval, then takes the median radius per group, the median across intervals per ICAO address, and finally the median across addresses. Paired differences compare categories 10 and 9 present within the same interval. Recentring removes shared offsets and can hide systematic shifts. Displacement compares early and late quarter medians for groups spanning five minutes with at least three observations in each quarter.

Selection requires an ICAO surface track reporting on-ground status, at most 0.5 kt and NACp 1–11. Runs last at least five minutes, with at most 30 s between changes and at most 10 m from the first point. Deletions and new tracks break runs. The sensitivity option requires reported zero speed and removes the spatial cut. Bootstrap intervals use 5,000 deterministic address resamples for groups with at least ten addresses. Correlated reception and environmental effects limit interpretation.

This measures local horizontal repeatability. There is no surveyed reference. The small-distance approximation assumes tracks away from the poles and date line. Change-only sampling omits repeated fixes. Stale speed and taxiing can contaminate stationary intervals. Measurements alone cannot certify the EPU bounds in the plot metadata. The plot retains qualifying observations in memory.

Codex assisted with the analysis, implementation, tests and documentation. The existing track engine and generated codec supply the observations.

For complementary displacement, paired common-center contrasts and selection checks run these after the plot.

```bash
python3 bench/aircraft/drift.py "$INPUT"
python3 bench/aircraft/aircraft_pairs.py "$INPUT"
python3 bench/aircraft/sensitivity.py "$INPUT" "$PRIVATE/scatter.json"
```

On the 123 h 26 min Chicago Beast capture (3,151,103,858 bytes), 81,860 changes in 1,079 intervals gave shared-center p95 radii of 5.620 and 1.835 m for NACp 9 and 10. Separate centers gave address-level medians of 0.964 and 0.674 m (66 and 373 addresses). Early-to-late median shifts were 2.324 and 0.678 m (28 and 367 addresses). For 42 paired addresses the recentered difference (10 minus 9) was −0.015 m with bootstrap interval [−0.167, +0.00011] m. With zero speed and no cap the median was zero for 37 paired addresses. Population differences do not establish an improvement within an aircraft.

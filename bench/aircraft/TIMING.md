# Recording time consistency

Before scoring, retain the supplied half-open 12 MHz tick split for both receivers. Development [0,28750000000), validation [31250000000,43750000000), final [46250000000,61502610560). Drop guard regions, reset all trackers and evidence, preserve same relative time across receivers by subtracting the common split start. Do not train or tune on December. Use the provisional shared horizontal reference only, no repairs.

Use Python with NumPy. Set A to bench/aircraft, Z to the paired export ZIP and D8 to the earlier receiver directory. Use an empty run directory.

    python3 "$A/split_beast.py" "$Z" run
    python3 "$A/raw_clock.py" "$D8"/rx?.beast run/?rx?.beast

For an independent path through the data, difference successive same-parity DF17 TC9–18 latitude residues using the nearest wrapped latitude cell. Use observations 0.3–3 s apart with signed north speed magnitude at least 60 m/s from TC19 within 2 s, changing at most 5 m/s. Compare signed displacement divided by average north speed to elapsed recording time. Scan 100 ms bins with five distinct overlapping addresses above 0.6 s excess, retaining highest support first and suppressing peaks within 3 s. December 8 shows no positive or negative clusters. December 9 final shows 21/20 positive and zero negative clusters. Estimates are descriptive, sensitive to position and velocity latency, and cannot establish absolute time or the cause of a discontinuity.

### Pressure-height cross-check

Run `python3 "$A/vertical_clock.py" "$D8"/rx?.beast run/?rx?.beast`. Use direct DF17 Q-coded barometric altitude and TC19 pressure-source vertical rate. At observed endpoints require a rate at most 2 s old, magnitude at least 1500 ft/min and change from the starting rate at most 256 ft/min. Compare signed height change divided by average endpoint rate with recorded duration for successive non-overlapping 4–6 s intervals. Mark those spanning a latitude peak detected on other address folds. Keep a separate ±3 s buffer class. Nominal sample ticks do not verify wall time.

|View|Crossing, >1 s / total|Median excess s|Buffer, >1 s / total|Other, >1 s / total|
|---|---|---|---|---|
|Dec 8 RX1|none|—|none|0/1084|
|Dec 8 RX2|none|—|none|0/1203|
|Development RX1|18/20|2.71|0/30|8/2414|
|Development RX2|19/22|2.07|1/30|10/2277|
|Validation RX1|30/42|2.09|5/82|0/1243|
|Validation RX2|28/37|2.22|1/69|0/1099|
|Final RX1|93/115|3.10|13/147|0/1200|
|Final RX2|67/82|3.34|12/119|2/1107|

This separate physical observable corroborates relative time compression across aircraft. It shares the recording chain. Do not infer hardware loss, repair timestamps, pool receiver counts or treat these samples as independent. Preserve the unchanged score and request original recorder overflow counters, sample timestamps or another independent time source. This also affects maneuver timing, velocity freshness, trajectory errors and outage studies.

See DISJOINT_CLOCK.md for address separation.

OpenAI Codex assisted with implementation, testing and analysis.

# Position sampling and parked precision

Set A to bench/aircraft, U to the release tools directory, RECEIVER to the authorized latitude,longitude (exported), and D8 to the earlier receiver directory. Use numbered Beast files and the time partitions below. No surveyed aircraft truth is available.

Before scoring, retain the supplied half-open 12 MHz tick split for both receivers. Development [0,28750000000), validation [31250000000,43750000000), final [46250000000,61502610560). Drop guard regions, reset all trackers and evidence, preserve same relative time across receivers by subtracting the common split start. Do not train or tune on December. Use the provisional shared horizontal reference only, no repairs.

### Parked interval selection

    python3 "$A/refresh_effect.py" "$U" "$D8"/rx?.beast run/?rx?.beast

Using the same upstream feed per stream, link qualifying intervals by shared aircraft and change timestamps. All 24 change-only December 9 intervals remain represented without splits. With unchanged refreshes included, 20 qualifying intervals have no qualifying predecessor, 10 overlap one and 6 combine several. Thus the net increase of 12 hides both selection and consolidation. In particular final RX2 goes from two to one because they join. Within each refresh-inclusive run recompute median radius on changes alone where both have at least ten observations per category. Median per-address change for NACp 10 was zero in five of six views, −0.32 m in validation RX2 (one address). December 8 retains two intervals per receiver, with median effects 0 and −0.09 m. Repeated coordinates are correlated. These measures cannot establish absolute GNSS error or the relative merit of NACp categories.

OpenAI Codex assisted with implementation, testing and analysis.

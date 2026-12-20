# What can unchanged accepted fixes explain?

Run `python3 validation/refresh_capacity.py RUN [RUN ...]` on each full 1× comparison folder (SBS_RESIDUALS.md). Run `python3 -m unittest discover -s validation -p test_refresh_capacity.py`. Python 3.12, standard library and existing project modules. Codex assisted with implementation and analysis.

Keep the historical numeric-address strict spatial graph and the original two denominators. First maximize matches from changed positions. Link accepted positions to changes by address, event nanoseconds and E7 coordinates, consuming each once. Only leftover accepted fixes repeating the prior coordinate can supplement the graph, and their edges must additionally have the same surface/airborne message class and be within one second. No unmatched emissions or unexplained missing flags in these runs. No supplemental edge counts toward official agreement.

Fixed counts the maximum supplemental support after freezing one deterministic maximum. Flexible permits alternating paths through matched changes. Insert all changes first and then each supplement using the existing augmenting matcher. Augmentation never uncovers a previously matched left vertex. Thus the original cardinality remains maximal and the final total is also maximum, giving the largest possible supplemental count. Check both properties exhaustively over 512 three-by-three graphs and all four priority splits. Cost per address is O(VE + V) for matching and O(V + E) storage aside from spatial candidate construction. Exact implementation depends on local density.

|Run|Matched / changes / SBS|SBS surplus|Fixed|Flexible|Still unsupported|
|---|---|---|---|---|---|
|November original and repair each|184970 / 185258 / 188785|3815|1781|3815|0|
|Dec 8 RX1|46538 / 46740 / 47895|1357|659|1357|0|
|Dec 8 RX2|30860 / 30931 / 31115|255|109|255|0|
|Dec 9 first 90 s RX1|6743 / 6799 / 6813|70|32|70|0|
|Dec 9 first 90 s RX2|5450 / 5487 / 5521|71|34|71|0|
|Synthetic original|23684 / 24542 / 23778|94|0|19|75|
|Synthetic repair|23761 / 24621 / 23778|17|0|15|2|

The real-data surplus is consistent with unchanged positions under some maximum assignments. Those assignments can remap changed positions across time. This is an upper bound on compatibility, not proof of source identity or a repaired score. The synthetic cases refute a universal refresh explanation. In particular the original 849 geometric-height cases concern the opposite direction (SYNTHETIC_TRUTH.md). Cross-run differences are not paired causal estimates. The 99.9% bidirectional criterion remains unmet.

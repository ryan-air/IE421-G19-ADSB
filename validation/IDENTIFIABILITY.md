# Which observations are unavoidably unmatched?

Use Python 3.12 and the fully sent 1x comparison folder from SBS_RESIDUALS.md.

    python3 validation/identifiability.py "$RUN"
    python3 -m unittest discover -s validation -p test_identifiability.py

Use the existing unrestricted numeric-address graph and maximum cardinality.
Retain both denominators and the strict per-axis tolerance. For each side,
start at all unmatched vertices. Reach a same-side vertex by following
an eligible edge then a matched edge back. A simple alternating path can
exchange its endpoints while keeping the count fixed. Conversely, the
symmetric difference with another maximum consists of cycles and even
paths, since neither matching admits augmentation. Thus an unreachable
matched vertex is always matched. Isolated vertices are always unmatched.
Any nonisolated unmatched vertex can trade with a neighbor's partner.
The added traversal and transpose cost O(vertices + edges) per address.
Exhaustive tests enumerate all 1,024 graphs at 3×3, 2×4 and 4×2 plus
two one-sided cases. Status refers to being matched, not partner identity.

|Chicago prefix|Always matched|Can change status|Never matched|Unmatched per maximum|
|---|---:|---:|---:|---:|
|Tracker|184803|244|211|288|
|SBS|175446|13339|0|3815|

Every maximum pairs 184970 of 185258 tracker and 188785 SBS rows.
Agreement remains below 99.9% in both directions. The 77 nonisolated
unmatched tracker slots are distributed across a possible 244 rows.
No individual SBS row is impossible to pair, despite a deficit of 3815.
These are marginal possibilities and need not hold simultaneously.
Neither timing nor physical message identity is proved by this result.

On the retained 60-second synthetic run (original setting) 858 tracker
rows were isolated and none could change status. Of 94 unmatched SBS
slots, 72 were isolated and the other 22 could move among 698 rows.
Codex assisted with development and testing.

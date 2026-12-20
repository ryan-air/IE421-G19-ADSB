# Are shared timing signals just the same aircraft twice?

Run `python3 "$A/disjoint_clock.py" run` after the partitioning step in TIMING.md. Run `python3 -B -m unittest test_disjoint_clock` in bench/aircraft. Uses existing exports and Python with NumPy. Codex assisted with design, implementation and analysis.

Apply the raw latitude and TC19 timing screen separately to even and odd direct DF17 addresses. Compare even RX1 with odd RX2, then reverse the address roles. No address can supply both sides of one comparison. Keep the original five-address minimum, time grid, 0.6 s excess and suppression rules. Pair sorted peaks one to one within one second inclusively. Compare 99 rotations of the second series by multiples of 1% of the split duration. A rotation wraps timestamps but matching remains linear. Count internal file boundaries at multiples of 1,250,000,000 Beast ticks from each file-aligned split start.

|Split|RX1 address parity|RX1 peaks|RX2 peaks|Pairs|Largest shifted count|
|---|---|---:|---:|---:|---:|
|Development|even|3|5|2|1|
|Development|odd|6|2|2|0|
|Validation|even|6|8|4|1|
|Validation|odd|10|7|6|2|
|Final|even|15|16|12|2|
|Final|odd|21|11|10|3|

No detected peak lies within one second of an internal file boundary. The observed synchrony survives removing shared addresses. A simple discontinuity at file joins is a poor explanation. Both views share the acquisition and export chain. These descriptive shifts are dependent and cannot localize a drop to hardware, software or conversion. The secondary design was fixed after observing the earlier full-address timing results. It is not a new blind experiment. No timestamps or forecast scores changed.

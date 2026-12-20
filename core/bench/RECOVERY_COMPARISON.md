# Same-sample DF17 recovery comparison

At revision `2385467`, the default decoder recovered 4,723 of 6,815 simulated
DF17 replies. Adding the Kalman fallback recovered five more. Starting from
the same default and running successive interference cancellation (SIC)
instead recovered 74 more, all from overlaps. The December 14 radio replay
also shows additions for both methods, but a substantial fraction lack a
second observation.

## What changed between runs

Every method starts cold on identical samples. The [comparison script](recovery_comparison.py)
uses the [existing repair modes](../scripts/paired-kalman-replay.py). All
counts below are **DF17 transmissions**, matched one-to-one by exact payload
and arrival time. Distinct aircraft count unique ICAO addresses.

| Method | Decoder configuration | Compare additions against |
|---|---|---|
| Clean | `adsb-demod --weak-bits 0` | Baseline |
| Bounded | `adsb-demod --no-track-position-prior` | Clean |
| Default | `adsb-demod` with the clean-track position prior | Bounded |
| Kalman | Default plus `--kalman-repair-fallback --kalman-repair-pool 24 --kalman-repair-nis-max 10` | Default |
| SIC | `adsb-sic` with defaults | Default |

The script checks the SIC first pass byte-for-byte against the default Beast
stream. Kalman and SIC are separate branches. Their incremental counts can
include the same transmissions.

## Truth-scored test

The 12-second, 150-aircraft scenario uses seed 20261219, a 13 dB noise
figure, 2.4 MS/s signed 16-bit samples and the [November 30 carrier-tail
and pulse-jitter settings](../README.md#synthetic-iq-workstream-a-readme_updatesmd-224).
The simulator supplies the payload and arrival time of each transmission.
The [truth scorer](../scripts/iq-score.py) uses the recorded sample-zero
origin and a four-sample tolerance. Every decoded DF17 matched a transmission.
No method lost a clean match or a match from its comparison row.

| Method | Exact DF17 | Aircraft | Isolated below 15 dB / 3,136 | Isolated ≥15 dB / 2,599 | Overlap below 15 dB / 594 | Overlap ≥15 dB / 486 | Absolute timing error p99 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Clean | 4,463 | 124 | 1,834 | 2,383 | 40 | 206 | 46.2 ns |
| Bounded | 4,686 | 125 | 2,025 | 2,390 | 50 | 221 | 46.4 ns |
| Default | 4,723 | 125 | 2,055 | 2,391 | 53 | 224 | 46.4 ns |
| Kalman | 4,728 | 125 | 2,059 | 2,391 | 53 | 225 | 46.4 ns |
| SIC | 4,797 | 125 | 2,055 | 2,391 | 99 | 252 | 46.4 ns |

## December 14 replay

We selected seconds **120 through 288, end excluded**, before running the
comparison. This window is disjoint from the first 100 seconds used in the
[three-aircraft beam study](../../bench/coherent/DEC14.md). Earlier work
used this same session for helicopter playback and generator checks.
The [December 9 follow-up](../../bench/coherent/DEC09_BATCH.md) uses 25
additional paired windows from a different day. Earlier studies also
used that session, so a test on a completely new session remains open.

For each tested channel the companion is the opposite Pluto channel with
repairs off. The two streams aligned at zero offset, with p99 error one
12 MHz tick across 4,396 inlier anchors. Exact companion matches allow
20 ticks (four samples). A clean decode from the independent RTL-SDR
provides additional evidence. Its clock drifts, so we fit a linear map
from alternating unique shared clean payloads in time order, using the
median rate across widely separated pairs and median offset. On the other
half, 535/538 RX1 anchors and 687/693 RX2 anchors fell within the 10 µs
RTL tolerance used in the beam study.

The table counts each addition once. **Companion** includes cases also
seen by RTL, with the count seen by both in parentheses. **RTL only**
counts additional matches. **Unresolved** means neither clean reference
provided a match. Shared signal conditions and decoder logic limit what
these counts establish about false repairs.

| Channel | Method | DF17 | Aircraft | Added | Lost | Companion (both) | RTL only | Unresolved |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| RX1 | Clean | 17,609 | 99 | — | — | — | — | — |
| RX1 | Bounded | 19,271 | 101 | 1,662 | 0 | 391 (52) | 14 | 1,257 |
| RX1 | Default | 19,567 | 101 | 296 | 0 | 69 (5) | 6 | 221 |
| RX1 | Kalman | 19,600 | 101 | 33 | 0 | 8 (2) | 0 | 25 |
| RX1 | SIC | 19,689 | 101 | 122 | 0 | 9 (0) | 1 | 112 |
| RX2 | Clean | 14,211 | 79 | — | — | — | — | — |
| RX2 | Bounded | 15,573 | 80 | 1,362 | 0 | 567 (31) | 34 | 761 |
| RX2 | Default | 15,801 | 80 | 228 | 0 | 85 (4) | 3 | 140 |
| RX2 | Kalman | 15,830 | 80 | 29 | 0 | 7 (1) | 1 | 21 |
| RX2 | SIC | 15,891 | 80 | 90 | 0 | 11 (0) | 1 | 78 |

SIC yielded more candidates than Kalman on both channels. Clean references
corroborated 10 of 122 SIC additions on RX1 and 12 of 90 on RX2. The
corresponding Kalman counts were 8 of 33 and 8 of 29. All paths preserved
the clean DF17 baseline. The incomplete coverage leaves the field error
rate open. Keep these modes experimental until independent sessions and
additional checks on unresolved replies are available.

## Reproduction

Run from the project root. The synthetic check requires Python 3, CMake
and a C++20 compiler. The recorded run additionally needs the [three local
streams with the documented hashes](../../bench/coherent/DEC14.md#input-checksums)
and about 1.7 GB of temporary space for a channel excerpt. Omit `--rtl`
for a two-channel comparison. Reports go to standard output as JSON and
decoder statistics go to standard error.

The SHA-256 digests of the two 168-second input windows were
`2738d5c263b80bb2ad49508b6f99f8937816ae38aefe8793cdfbd065ed673cfe` (RX1)
and `56704dd1d442b12ecb1065c0419785a9d1593c9fcb1c019b866c93deb6cdc0c3` (RX2).

```sh
cmake -S core -B core/build/recovery -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF
cmake --build core/build/recovery --target adsb-demod adsb-sic adsb-iqsynth -j 4
tools=core/build/recovery/tools
python3 -m unittest discover -s core/bench -p test_recovery_comparison.py
python3 core/bench/recovery_comparison.py "$tools" --synthetic
capture=20261214T192114.916818175
source_prefix="data/local-recordings/$capture/$capture"
python3 core/bench/recovery_comparison.py "$tools" --start 120 --seconds 168 \
  --pair "${source_prefix}_rx1.dat" "${source_prefix}_rx2.dat" \
  --rtl "${source_prefix}_RX_RTLSDR1.dat"
```

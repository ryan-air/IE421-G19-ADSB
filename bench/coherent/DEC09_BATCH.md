# December 9 paired receiver study

The batch starts at **08:37:52.497288543** and ends at **09:21:16.663955209**
on the December 9 capture clock. These are the second and third timestamps
in the filenames. The session prefix is 08:20:30.830621876. The start
follows the last contiguous window in the [earlier forecast
replay](../results/kalman-forecast-pilots/gateway-comparison/summary.csv).
The project has used other intervals of this recording. This test adds
time coverage within one session.

The [25-window CSV](../results/dec09-batch/windows.csv) contains aggregate
counts and measurements. Its `ordinary`, `legacy` and `fallback` columns
correspond to bounded repair, default and Kalman in the comparison below.
Window counts can be summed for transmissions. Distinct addresses and the
pooled gain median require the underlying local reports.

## What each receiver contributed

Across **43 minutes and 24.17 seconds**, the two channels together decoded
**610,361 distinct clean DF17 replies** from **544 ICAO addresses**. Of
these addresses, 435 had a decoded airborne position. RX2 added 127,890
replies beyond RX1 alone, a 26.5% increase. All 25 pairs aligned at zero
whole samples, with 3,266 to 4,305 unique shared timing anchors per pair.

| Receiver coverage | Replies |
|---|---:|
| RX1 only | 286,004 |
| Both | 196,467 |
| RX2 only | 127,890 |
| **Distinct transmissions** | **610,361** |

The steered beam beat the stronger individual receiver on **49,409 of
82,792** replies with all three SNR estimates (59.7%). The pooled median
gain was **+0.52 dB**, with window medians from +0.26 to +0.93 dB. Only
13.6% of the clean union had all three measurements. The [December 14
capture](DEC14.md#rf-measurements-and-rotorcraft) had a +1.36 dB median
on its own eligible subset. The mix of traffic and measurable replies
differs across captures.

## Decoder recovery

Successive interference cancellation (SIC) added more candidate replies
than the Kalman fallback in all 25 windows on each channel. Clean companion
matches supported 11.7% of SIC additions on RX1 and 9.6% on RX2, versus
19.8% and 30.4% of Kalman additions. SIC still had more companion matches
in absolute counts on both channels. A companion match means the other
receiver already decoded that reply. These additions therefore measure
**per-channel recovery**. Estimating new transmissions across both
channels requires a separate union comparison.

| Receiver | Method | Total DF17 | Added | Lost | Clean companion | Unresolved |
|---|---|---:|---:|---:|---:|---:|
| RX1 | Clean | 482,471 | — | — | — | — |
| RX1 | Bounded repair | 526,628 | 44,162 | 5 | 9,284 | 34,878 |
| RX1 | Default | 533,865 | 7,239 | 2 | 1,580 | 5,659 |
| RX1 | Kalman | 534,690 | 825 | 0 | 163 | 662 |
| RX1 | SIC | 539,486 | 5,621 | 0 | 656 | 4,965 |
| RX2 | Clean | 324,357 | — | — | — | — |
| RX2 | Bounded repair | 355,417 | 31,064 | 4 | 11,945 | 19,119 |
| RX2 | Default | 360,829 | 5,412 | 0 | 1,821 | 3,591 |
| RX2 | Kalman | 361,470 | 641 | 0 | 195 | 446 |
| RX2 | SIC | 363,227 | 2,398 | 0 | 231 | 2,167 |

Bounded repair is compared with clean, default with bounded, and both
Kalman and SIC separately with default. Their candidates can overlap.
Every SIC first pass matched the default Beast output byte for byte.
Clean counts agreed between the RF and recovery runs for all 50 files.
The companion clock fit gave zero offset throughout. The largest
window-level p99 alignment error was nine 12 MHz ticks (0.75 µs).

The table and CSV preserve the original measurements at `2385467`.
Relative to the clean baseline, bounded, default and Kalman each missed
five RX1 and four RX2 replies. SIC missed two RX1 replies. The follow-up
below explains the nine bounded losses.

### Why bounded repair skipped nine clean replies

**All nine clean DF17 preambles fell inside a gap in the decoder's scan.**
In each case the decoder repaired one weak bit in a preceding reply
from a different address. At the default 16 µs overlap, it resumed
searching about 48 µs after a short message started or 104 µs after a
long one started. That was 1–34 samples past the clean preamble.
The initial search for nearby DF17 additions found three of the earlier
replies. Five were DF11 and one was DF18.

We replayed each affected file from sample zero with `--weak-bits 0`
and with `--no-track-position-prior`. We traced the candidate sample,
flipped bit and next scan sample in [the demodulator](../../core/src/demod/demod.cpp).
Every clean payload passed its CRC check and was absent from the original
bounded stream within ±200 µs. Each row gives the 12 MHz clean timestamp
relative to the start of that file, the repair's zero-based bit index,
the time between the two messages, and how far the old scan advanced
past the clean candidate at 2.4 MS/s. The [nine event traces](../results/dec09-batch/causes.csv)
give the clean start and original resume sample for each event.

| Window start | Channel | Clean tick | Prior format | Bit | Gap (µs) | Samples late |
|---|---|---:|---|---:|---:|---:|
| 08:43:04 | RX1 | 997225116 | DF11 | 33 | 33.667 | 34 |
| 08:43:04 | RX2 | 1090457061 | DF17 | 107 | 99.417 | 11 |
| 08:50:01 | RX2 | 646110360 | DF11 | 43 | 47.333 | 1 |
| 08:53:29 | RX2 | 238890825 | DF11 | 40 | 40.500 | 18 |
| 08:55:14 | RX1 | 1053511580 | DF11 | 42 | 45.333 | 7 |
| 08:56:58 | RX1 | 267160626 | DF17 | 101 | 97.417 | 16 |
| 08:58:42 | RX2 | 984138600 | DF17 | 106 | 103.250 | 2 |
| 09:02:10 | RX1 | 634635680 | DF11 | 41 | 45.417 | 7 |
| 09:02:10 | RX1 | 1024569278 | DF18 | 111 | 101.500 | 6 |

The deepest overlap was 30.33 µs. The decoder now checks the last 32 µs
after a weak-bit repair, extending a safeguard previously limited to
extended position repairs. Only full CRC matches can pass in the extra
interval. An explicit zero overlap still disables it.

**Eight-file replay.** Bounded repair restored the nine missing messages
with identical payloads, timestamps and signal bytes. It retained all
622,587 previous Mode S outputs in order and added nothing else.
Default and Kalman also preserved all 130,632 clean DF17 replies in
those files. Each recovered the same nine at their exact timestamps.

| Decoder | Original DF17 | After fix | Clean DF17 missed after fix |
|---|---:|---:|---:|
| Bounded | 142,564 | 142,573 | 0 |
| Default | 144,538 | 144,547 | 0 |
| Kalman fallback | 144,774 | 144,783 | 0 |

**Full batch.** We checked the SHA-256 hashes of all [50 channel files](../results/dec09-batch/retention.csv)
and ran bounded repair from the beginning of each file. We matched
the saved clean RF observations one-to-one by channel, exact payload
and time within 20 ticks of the 12 MHz clock. The patched decoder kept
**806,828 of 806,828** clean DF17 replies. A reply decoded on both
receivers counts twice here and once in the 610,361-reply union.

| Receiver | Clean DF17 | Bounded before | Bounded after | Clean losses before → after |
|---|---:|---:|---:|---:|
| RX1 | 482,471 | 526,628 | 526,633 | 5 → 0 |
| RX2 | 324,357 | 355,417 | 355,421 | 4 → 0 |

The other 42 files each had the same bounded DF17 count as before.
Only the eight affected files received the comparison of every original
Mode S output, including the signal byte and output order.

Three of the nine already had a clean match on the other receiver.
A [timing-cued pulse check](track_pass.py) reproduced all 112 bits on
at least one receiver for every event, including two additional matches
on the opposite receiver. In the traces, `direct` marks a clean companion
decode. The `local_cue` and `other_cue` flags indicate timing-cued matches
on the affected receiver and its companion, respectively.

The [regression test](../../core/tests/test_demod.cpp)
`Demod.WeakRepairRetainsOverlappingCleanReply` synthesizes 30 µs and
17 µs overlaps after short and long repairs. It checks exact payloads
and arrival times, split input, and the explicit zero-overlap setting.
`Demod.WeakRepairExtraIntervalRequiresFullCrc` verifies that a DF11 with
a nonzero interrogator code passes only in the ordinary search.
The [five-method simulation](../../core/bench/RECOVERY_COMPARISON.md#truth-scored-test)
gave identical results before and after the change, with zero unmatched
DF17 outputs. Deeper overlaps and the accuracy of the preceding repairs
remain separate questions.

## What a beam actually decoded

In the **first pair only**, we selected the three eligible aircraft with
the most shared replies in the first 24 seconds. The next 72 seconds gave
twelve six-second windows per aircraft. We kept the 13 windows with
sufficient fixed-phase history and filled the remaining 23 with the
[one-second tracking method](TRACK_PASS.md#one-second-phase-tracking).
All 36 aircraft-windows qualified after tracking.

| Track | Either receiver | Equal beam | Added | Missed | Restored by weighting | Further additions | Receivers plus all beams |
|---|---:|---:|---:|---:|---:|---:|---:|
| GJS4614 | 394 | 389 | 2 | 7 | 6 | 3 | 399 |
| RPA4393 | 371 | 364 | 5 | 12 | 12 | 2 | 378 |
| SKW419T | 374 | 350 | 6 | 30 | 27 | 1 | 381 |
| **Total** | **1,139** | **1,103** | **13** | **49** | **45** | **6** | **1,158** |

Equal weighting missed 49 replies from the two receivers. Favoring either
receiver by 4:1 in amplitude restored 37 of them and added six more.
The 16:1 paths restored eight more. All five beam paths together missed
four RX2-only replies. **Keep both individual paths** and merge the beam
outputs with them. That combination added 19 replies (1.67%) in this test.

A second decoder in MATLAB recovered 12 of the 13 equal-beam additions on
the equal beam and the remaining one on a weighted beam. It reproduced
the six further additions and 45 restorations on the corresponding
weighted signals. Two of the 19 additions also appeared on time-cued
MATLAB RX1 snippets. The checks used the same IQ and cannot establish
independent radio ground truth.

## Phase transfer between days

The December 14 fits predicted 66,965 eligible December 9 bursts from 224
distinct test addresses. The table gives medians across 25 window scores.

| Model | Median absolute phase error | Windows beating constant |
|---|---:|---:|
| Constant training phase | 83.5° | — |
| Level, 3.048 m | 73.4° | 21/25 |
| Free tilt and length | 72.9° | 21/25 |

The direction-dependent models often improved the prediction, but the
remaining phase errors were large. These are inter-channel phase errors.
Absolute bearing still requires an independent geometry check and
resolution of the multiple directions consistent with a measured phase.

The [follow-up antenna comparison](RECORDINGS.md#which-lab-antenna-was-rx1)
relaxed the length constraint and tested both channel orders. Its best
horizontal spacing was about 3.94 m. It pooled each date and scored each
unseen aircraft once across all files, so the scores differ in aggregation
from the per-window results above.

## Traffic and carrier measurements

We took the first 30 seconds of the first, middle and last pairs, using
the [November calibration settings](check_simulator.py) at revision
`2385467`. Values are medians across three clips or three 150-aircraft
simulation seeds (421, 422 and 423). The site point for the
Doppler correction is an assumption shared with the phase study.

| Metric | December 9 RX1 | December 9 RX2 | November simulator settings |
|---|---:|---:|---:|
| Decoded Mode S frames/s | 804.3 | 537.4 | 673.5 |
| DF0/s | 411.1 | 242.2 | 0 |
| DF17/s | 196.3 | 146.3 | 480.0 |
| Distinct DF11/17/18 addresses | 165 | 115 | 136 |
| Main carrier group spread (kHz) | 15.2 | 13.8 | 15.0 |
| Aircraft >30 kHz above group center | 14.2% | 16.3% | 31.9% |
| Median absolute fitted drift (Hz/s) | 2.28 | 1.97 | 0.85 |

The simulator approximated the main carrier spread. Its DF17 rate was
more than twice the observed rate on either channel, and its high-offset
tail was larger. The newer [traffic mix option](../../core/README.md#calibrated-to-real-recordings)
was added after this benchmark. Testing `--traffic-mix real` against these
same windows would show how much of the DF0 and DF17 discrepancy remains.

## First-window replay

The prepared [Workbench run](RECORDINGS.md#open-a-large-local-capture-on-the-dashboard)
uses the 08:37:52 pair, including carrier fits for 18,506 RX1 and 13,095
RX2 replies. In the [six-second endpoint test](../../core/bench/score_endpoint_probability.mjs)
for higher course changes, the turn-aware model placed 15/15 RX1 and 12/13
RX2 predictions within 100 m of a later fix. Constant velocity reached
9/15 and 7/13 respectively. These are small, overlapping samples.

## Method

Each 1,000,000,000-byte file contains 250,000,000 complex SC16Q11 samples.
At 2.4 MS/s a pair covers 104.1667 seconds. RX1 and RX2 cover the same
time. Each analysis starts cold at the file boundary. That resets decoder
history, phase pilots and position tracks. We count ICAO addresses once
across the batch, even when an aircraft appears in several windows.

* **Coverage.** With weak-bit repair disabled, match DF17 replies by all
  112 payload bits and arrival within 20 ticks of the 12 MHz clock
  (1.67 µs). The [RF analyzer](RECORDINGS.md#measure-individual-channels-and-a-steered-sum)
  counts each shared transmission once. A position requires an airborne
  fix in at least one window.
* **Beam gain.** For a reply with both individual SNRs and a steered SNR,
  subtract the stronger individual SNR from the steered SNR in dB. Pool
  those differences across replies. Steering requires at least three
  earlier strong shared replies for the same aircraft in the preceding
  12 seconds. This measures a selected subset of known replies. Finding
  additional transmissions would require decoding combined IQ separately.
* **Recovery.** Run the [five decoder configurations](../../core/bench/RECOVERY_COMPARISON.md#what-changed-between-runs)
  on the full files. Check each addition against an unused clean decode
  on the other channel. The Pluto channels share an installation and a
  decoder. A missing match leaves the addition unresolved. This capture
  has no independent RTL reference.
* **Phase.** Use the [December 14 pair](DEC14.md#input-checksums) for
  training and each December 9 window for validation. Exclude eligible
  validation aircraft from training. Assume the same site, receiver order
  and phase reference across sessions, nominal 3.048 m separation and zero
  barometric height correction. Each window score is the median across
  eligible aircraft of their median absolute wrapped phase errors.
  Aircraft recur across windows. Neither the shared installation nor the
  antenna vector has been independently surveyed.

## Reproduce from verified local files

Use the [Box workflow](../../data/BOX_IQ_PULL.md) for acquisition. Keep the
ledger, receiver location, raw files and per-aircraft reports private.
The following offline replay uses Python 3.11+, NumPy, SciPy and the C++20
tools. Run from the project root. The reference site JSON must include the
ordered December 14 channel hashes in `inputs`, `rx1`, `spacingM` and
`baroToEllipsoidOffsetM`. Set `raw` to the directory containing the
original three-timestamp December 9 filenames.

```sh
cmake -S core -B core/build/paired -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF
cmake --build core/build/paired --target adsb-demod adsb-sic adsb-beast-import adsb-decode adsb-carrier adsb-iqsynth -j 4
tools=core/build/paired/tools
ref=20261214T192114.916818175
site=data/local-recordings/$ref/site.json
raw="$HOME/Downloads"
out=data/box-rx-pull/dec09-reproduction
mkdir -p "$out"
python3 bench/coherent/analyze_recording.py "data/local-recordings/$ref/${ref}_rx1.dat" \
  --rx2 "data/local-recordings/$ref/${ref}_rx2.dat" --format sc16q11 --rate 2400000 \
  --tools "$tools" --output "$out/reference.json"
python3 - "$raw" "$tools" "$out" "$site" <<'PY'
from pathlib import Path
import subprocess, sys
raw, tools, out, site = map(Path, sys.argv[1:])
start, end = "20261209T083752.497288543", "20261209T092116.663955209"
paths = sorted(p for p in raw.glob("20261209T082030.830621876_*_*_rx1.dat")
               if start <= p.name.split("_")[1] < end)
assert len(paths) == 25
for rx1 in paths:
    _, begin, stop, _ = rx1.name.split("_")
    assert begin == start
    rx2 = rx1.with_name(rx1.name.removesuffix("rx1.dat") + "rx2.dat")
    assert rx1.stat().st_size == rx2.stat().st_size == 1_000_000_000
    subprocess.run([sys.executable, "bench/coherent/analyze_pair.py", rx1, rx2,
                    "--reference", out / "reference.json", "--site", site,
                    "--tools", tools, "--output", out], check=True)
    start = stop
assert start == end
PY
python3 bench/coherent/summarize_batch.py "$out" --expected 25 \
  --csv "$out/windows.csv" > "$out/summary.json"
```

The [pair runner](analyze_pair.py) refuses to replace existing reports.
Use a fresh output directory for a new run. The [summarizer](summarize_batch.py)
checks ordered input hashes, sample ranges, time ordering and consistency
of tools and references across windows. The measurement run used separate
release builds of the RF and recovery tools at revision `2385467`. For
different build directories, pass `--recovery-tools` to the pair runner.
The CSV includes the clean decoder counts less the corresponding RF counts
so differences from deduplication or trimming can be checked directly.

### First pair and simulator samples

The additional beam decodes require MATLAB and the same decoder for all
steps. Use the variables above and set `matlab` to the MATLAB executable.
The first command selects the three tracks. The next reuses those tracks
and preserves qualified fixed-phase windows.

```sh
pair="$raw/20261209T082030.830621876_20261209T083752.497288543_20261209T083936.663955209"
rx1="${pair}_rx1.dat"
rx2="${pair}_rx2.dat"
capture='December 9 2026 08:37:52.497288543'
demod="$tools/adsb-demod"
python3 bench/coherent/track_pass.py "$rx1" "$rx2" "$tools" "$out/pass.json" --capture "$capture"
python3 bench/coherent/track_phase.py "$rx1" "$rx2" "$demod" "$out/tracked.json" \
  --capture "$capture" --sparse-pilots --tracks A70B2F A4C8DE A05910 \
  --reference "$out/pass.json" --replay-output "$out/merged.json"
checked="$out/pass-checked.json"
python3 bench/coherent/check_track_pass.py "$rx1" "$rx2" "$out/merged.json" "$checked" "$matlab" "$demod"
for ratio in 4 16
do
  python3 bench/coherent/check_beam_weights.py "$rx1" "$rx2" "$checked" "$demod" \
    "$out/weight-$ratio.json" --ratio "$ratio"
  python3 bench/coherent/verify_beam_weights.py "$rx1" "$rx2" "$checked" \
    "$out/weight-$ratio.json" "$matlab" "$out/checked-$ratio.json"
done
```

For each aircraft and six-second interval, use `compare_window` followed
by `summarize` in [merge_beam_weights.py](merge_beam_weights.py) on the
two checked rows in ratio order. An event can appear in both weight
studies. Count it once. To reproduce carrier and traffic measurements,
take the first 288,000,000 bytes per channel of windows 1, 13 and 25
(08:37:52, 08:58:42 and 09:19:32). Call [check_simulator.measure](check_simulator.py)
on each excerpt with the tool directory, excerpt path, `"sc16q11"` and
the reference site's `rx1` coordinates as a comma-separated string.

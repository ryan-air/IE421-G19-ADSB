# ADS-B replay measurements

## Chicago traffic on the main map

The [main map](bench/group05/README.md) at 0:20 replays recorded ADS-B traffic
over Chicago at normal speed. The December 9 recording begins at 08:37:52.
More than 30 aircraft are in view about 67 seconds into the replay. The yellow
cones project the paths ahead. The potential-conflict alert changes as new
position reports arrive. It flags a prediction and does not establish that two
aircraft actually came too close.

At 0:29.5 the [IQ Workbench](bench/iq-gui/USER_GUIDE.md) switches to a
simulation. Two transmissions start 20 microseconds apart. The C++ decoder
reads six of the nine scheduled messages, including two of the four that
overlap another transmission.

## Probabilistic bit estimation

The graphic at 0:43 uses one noisy callsign bit from the
[decoder test](core/tests/test_demod.cpp) named
`BitPosteriorCombinesRfEvidenceAndVerifiedPrior`. The percentages describe
the model’s estimate for this bit. The Chicago map and the helicopter pass
are separate recordings.

A stronger pulse in the first half favors a one. In the second half it favors
a zero. Here the two energies are 1.0 and 1.1. With a pulse estimate of 1.0
and variance of 0.25, the [bit estimator](core/include/adsb/demod/bit_posterior.hpp)
gives log odds of −0.4 and a **40.1%** probability of a one.

The earlier verified callsign had a one in this position. The model assigns
a 95% probability to that bit repeating. Adding the log prior odds
`ln(0.95 / 0.05)` raises the estimate to **92.7%**. The video rounds both
values to whole percentages.

The [decoder](core/src/demod/demod.cpp) uses this prior for callsign bits
when a clean identification message from the same aircraft and type code
is available within 30 seconds. Positions and velocities can change quickly,
so they don’t get that callsign prior. The decoder ranks candidate bit flips
and checks each proposed repair against the cyclic redundancy check (CRC)
and a known aircraft address.

## December 14 helicopter results

The [five-minute demo](DEMO.md) shows **62 additional messages** from two
helicopters over IQ seconds 24–288. We decoded the two synchronized channels
of a Pluto+ radio separately and counted each broadcast once, giving 745.
Combining the signals brought the total to **807**, an increase of
**62 ÷ 745 = 8.3%** after rounding.

| Aircraft | Either channel | Extra position | Extra velocity | Other extra | Added | Total | Gain |
|---|---:|---:|---:|---:|---:|---:|---:|
| N4174L | 497 | 11 | 8 | 1 | 20 | 517 | 4.0% |
| N145MC | 248 | 16 | 20 | 6 | 42 | 290 | 16.9% |
| Both | 745 | 27 | 28 | 7 | 62 | 807 | 8.3% |

The recorded-pass lab shows the [first test](bench/coherent/DEC14.md#helicopter-replay-results).
We estimated relative phase from earlier shared replies in 19 of 88 six-second
windows, counting each helicopter separately. We kept all 461 original reports
and added 20. For the [remaining 69 windows](bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows),
we used the antenna geometry estimated on December 9 and recent aircraft fixes.
We retained 284 original reports and added 42. The full-pass denominator
includes windows where we lacked a recent fix and could not steer.

The presentation includes both experiments. The [dashboard walkthrough](bench/group05/README.md#helicopter-demo-script)
uses the first experiment. At 3:39 the video
jumps from IQ 160.720 s to 173.079 s. The recovered position report takes
N4174L from +9 to +10. N145MC goes from +16 to +26 over the same interval.
At 4:14 the video shows the first test on N4174L, followed by the full
result for both helicopters at 4:35.

## One position report at 173.079 seconds

The 112-bit frame `8FA4F1105882A76F730FB312981F` identifies aircraft A4F110
(N4174L). Its [type code](core/include/adsb/modes/decoder.hpp) is 11 and its
[barometric altitude field](core/src/modes/altitude.cpp) `0x82A` decodes to
**1,300 ft** of pressure altitude. In the video, the orange digits mark bits
41–52, immediately after `8FA4F11058`. The map interpolates the marker between fixes.

The two channels originally yielded position reports at IQ seconds 172.561341
and 173.505280. The extra report split this **944 ms** interval into **518 ms**
and **426 ms**. Other message types arrived in between. Assessing average
latency or forecast accuracy requires a separate test.

The receiver used [five earlier shared replies](bench/coherent/track_phase.py)
to estimate phase for second 173. Neither channel alone decoded this frame.
Magnitude combining also recovered it, so the example demonstrates the value
of combining channels without isolating the effect of phase alignment.

## Which aircraft best matched the light?

We [compared nine flight paths](bench/coherent/SKYLINE.md#camera-fit-and-candidate-checks) with the moving light. Each candidate had a valid projected position in the 4K image for at least half the check observations. Three other aircraft supplied the camera fit. N4174L had no weight in that fit.

| Radio track | Eligible frames | Median distance to the light |
|---|---:|---:|
| N4174L (A4F110) | 104 | 5.33 pixels |
| Next closest (A70151) | 95 | 257.35 pixels |

These distances use the original 3840 × 2160 pixel grid. The skyline comparison at 3:15 shows the projected locations over time. The numbers summarize each track’s eligible frames across the clip. The [saved pixel errors](bench/results/dec14-skyline-errors.csv) place N4174L within ten pixels of the light in 100 of 104 frames. The orange marker is the projection of another radio track.

We used the same clock alignment for all candidates. In a separate test at 3:27, shifting N4174L’s track by 0.789 seconds increased the median distance to 28.21 pixels. This evidence supports N4174L as the best match in one selected recording. It leaves the visual identification provisional.

## How the helicopter counts were checked

The [channel union](core/scripts/coherent_iq.py) merges identical payloads within
20 ticks of a 12 MHz clock. For [beam additions](bench/coherent/check_beam_weights.py),
an identical payload on either channel within ±2,400 ticks (±200 µs) rules out
a new report. [Cross-weight matching](bench/coherent/merge_beam_weights.py) uses
the same 200 µs tolerance. MATLAB reproduced all 62 payloads on the combined
samples within ±20 ticks (±1.67 µs). Across the demo, 47 messages came through
with equal weighting and another 15 required unequal weights.

One original addition also decoded on RX2 in MATLAB. It still counts against
the C++ baseline. The [geometry replay](bench/coherent/recover_geometry.py)
excluded all single-channel matches from either decoder. Applying that
stricter check throughout gives 61 additions (8.2%). The [camera check](bench/coherent/SKYLINE.md)
concerns the trajectory and cannot verify message bits.

Run from the repository root with Python 3. This recounts the
[original report](bench/matlab/beamforming/dec14-helicopters.json) and
[geometry recoveries](bench/matlab/beamforming/dec14-geometry.json) against
the [radio log](bench/matlab/beamforming/dec14-helicopters-rf.jsonl).

```sh
python3 - <<'PY'
import json
from collections import Counter
from pathlib import Path

folder = Path('bench/matlab/beamforming')
report = json.loads((folder / 'dec14-helicopters.json').read_text())
tracks = report['tracks']
recovery = json.loads((folder / 'dec14-geometry.json').read_text())
with (folder / 'dec14-helicopters-rf.jsonl').open() as stream:
    header = json.loads(next(stream))
    hz = header['clockHz']
    baseline = [e for e in map(json.loads, stream) if e['source'].startswith('RX')]
assert header['inputs'] == report['inputs'] == recovery['inputs']

def tc(e):
    return int(e['payload'][8:10], 16) >> 3

extras = []
for icao, track in tracks.items():
    rows = [r for r in track['trials'] if r['status'] == 'scored']
    first = [e for r in rows for e in r['additions'] + r['weighted']['added']]
    added = first + recovery['tracks'][icao]
    counts = Counter(map(tc, added))
    original = sum(e['payload'][2:8] == icao for e in baseline)
    assert original == sum(r['union'] for r in track['trials'])
    for e in added:
        assert e['payload'][2:8] == icao
        assert not any(b['payload'] == e['payload'] and abs(b['tick'] - e['tick']) <= 2400
                       for b in baseline + extras)
        extras.append(e)
    other = len(added) - counts[11] - counts[19]
    print(track['callsign'], original, counts[11], counts[19], other,
          len(added), original + len(added), f'{len(added)/original:.1%}')

assert (len(baseline), len(extras)) == (745, 62)
print('Both', len(baseline) + len(extras), f'{len(extras)/len(baseline):.1%}')

t = next(e['tick'] for r in tracks['A4F110']['trials'] for e in r.get('additions', [])
         if e['payload'] == '8FA4F1105882A76F730FB312981F')
pos = [e['tick'] for e in baseline if e['payload'][2:8] == 'A4F110'
       and (9 <= tc(e) <= 18 or 20 <= tc(e) <= 22)]
a, b = max(i for i in pos if i < t), min(i for i in pos if i > t)
print('IQ seconds', [round(i / hz, 6) for i in (a, t, b)])
print('Gap and parts (ms)', [round(i * 1000 / hz) for i in (b-a, t-a, b-t)])
PY
```

## The December 9 replay

### Coverage on the main map at 4:40

We counted distinct ADS-B broadcasts in downlink format 17 (DF17) that each
channel decoded without bit repair. The [paired receiver study](bench/coherent/DEC09_BATCH.md)
covers 25 consecutive pairs of files totaling 43 minutes and 24 seconds.
The video shows an excerpt of the recorded traffic beside the totals for the whole study.

| December 9 coverage | Broadcasts |
|---|---:|
| First channel alone (RX1) | 482,471 |
| Second channel alone (RX2) | 324,357 |
| Heard on both channels | 196,467 |
| Heard only on RX2 | 127,890 |
| Distinct broadcasts across both | 610,361 |

Subtracting the 196,467 duplicates from the 324,357 reports on RX2 gives
127,890 additional broadcasts. Dividing by 482,471 gives a **26.5% gain**
over RX1. The [per-window results](bench/results/dec09-batch/windows.csv)
list the counts as `rx1`, `rx2`, `both` and `union`. This comparison counts
messages that at least one channel decoded independently. The **8.3%** result
on December 14 measured the extra benefit of combining the underlying signals
on two specific helicopter tracks.

### Proposed live test

A future team could compare a radio timestamp with the time the corresponding
update first appears on a live map. Start with synchronized clocks, measure
both ordinary and recovered reports, and check the slowest 1% of updates.
Use a separate receiver to cross-check recoveries. Report unresolved cases
separately. The demo gives replay results and makes no live latency claim.

### Additional check for missed messages during repair

In a [separate test on the same files](bench/coherent/DEC09_BATCH.md#why-bounded-repair-skipped-nine-clean-replies),
we started with clean messages and checked which ones the decoder retained with bounded weak-bit repair enabled.

| Channel | Clean DF17 decodes with repair off | Missing before the fix | Missing after the fix |
|---|---:|---:|---:|
| RX1 | 482,471 | 5 | 0 |
| RX2 | 324,357 | 4 | 0 |
| Both channels counted separately | 806,828 | 9 | 0 |

### Why one repair hid another message

The first [event trace](bench/results/dec09-batch/causes.csv) comes from RX1 in the file starting at 08:43:04. The timeline starts at the preamble of a short Mode S message (DF11). It lasts 64 µs. A clean ADS-B message (DF17) began 33.667 µs into it. The decoder repaired one weak bit in the first message and resumed searching at about 48 µs, 34 samples past the second preamble at 2.4 million samples per second.

After a weak-bit repair, the [decoder](core/src/demod/demod.cpp) now checks the final 32 µs of the message for another start. The example shows the search resuming at about 32 µs. The extra 16 µs admit only full cyclic redundancy check (CRC) matches.

### How we checked the fix

The [retention log](bench/results/dec09-batch/retention.csv) records nine misses across eight files. All nine returned with identical payloads, timestamps and signal bytes. Across the full set of 50 files, matching required the same channel and payload within 20 ticks of the 12 MHz clock (about 1.67 µs).

The [window totals](bench/results/dec09-batch/windows.csv) include 196,467 broadcasts heard on both channels. Counting those once gives **610,361 distinct clean broadcasts**. Three of the nine already had a clean match on the other channel. The result measures retention of previously decoded messages on this recording. Reception rates for all transmissions and the accuracy of new candidates remain open questions.

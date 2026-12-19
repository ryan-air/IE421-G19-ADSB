# Track-steered paired IQ replays

The Spring dashboard's **Recorded aircraft passes** view compares four
104.167-second, 2.4 MS/s excerpts from two recording sessions. The map uses recorded ADS-B position fixes.
The steered results are offline DF17 decode measurements on the original complex
RX1/RX2 samples. The array simulator is a separate idealized experiment.

## Original December 9 result

| Track | Scored / attempted windows | Either RX | Steered alone | New over either RX | New repeated by MATLAB on beam | Baseline replies missed by beam |
|---|---:|---:|---:|---:|---:|---:|
| AAL2137 (ADC532) | 10 / 12 | 319 | 301 | 3 | 2 | 21 |
| ENY4096 (A3B7F4) | 3 / 12 | 68 | 19 | 1 | 1 | 50 |
| SWA2721 (AAADDC) | 12 / 12 | 273 | 271 | 8 | 8 | 10 |

The union plus beam recovered 672 target replies across the scored windows,
compared with 660 for the individual-channel union. Nine of the 12 additions
were absent from magnitude combining. MATLAB reproduced 11 additions on the
beam; it also decoded one of those from RX1 in a candidate-centered excerpt.
The equal-window C++ single-channel controls reproduced zero. Ten additions
therefore have a second decoder match on the beam and no single-channel match
in either decoder. All 12 have valid DF17 checksums. The remaining beam
candidate has a matching timing-cued pulse reading but lacks MATLAB confirmation.

The beam alone missed 81 replies in the baseline union. The opposite-phase
control decoded 161, 69 and 32 target replies respectively, compared with
301, 19 and 271 on the steered beam. ENY4096 illustrates the limits of a
fixed phase over six seconds. These original results use one excerpt and overlapping
calibration periods. The 25 scored track-windows are not independent passes.

## Fixed-phase follow-up passes

The same executable, track selection, prior-phase gate, matching tolerance and
six-second scoring windows were used for all three new excerpts. All selected
aircraft are included. A dash denotes a pass without qualifying windows.
Corroborated additions decoded on the beam with MATLAB and were absent in both
the matched C++ individual-channel controls and the MATLAB individual-channel
checks. The original comparison is excluded from these follow-up rows.

| Recording excerpt | Track | Scored/tried | Either RX in scored windows | New | Gain | Corroborated |
|---|---|---:|---:|---:|---:|---:|
| [Dec 8, +0 s](../matlab/beamforming/dec08-start.json) | SWA1855 (ABF2C2) | 3/12 | 101 | 1 | 1.0% | 1 |
| [Dec 8, +0 s](../matlab/beamforming/dec08-start.json) | EDV5527 (A7DADC) | 7/12 | 216 | 1 | 0.5% | 1 |
| [Dec 8, +0 s](../matlab/beamforming/dec08-start.json) | SWA1536 (A2E28F) | 12/12 | 379 | 3 | 0.8% | 3 |
| [Dec 8, +580 s](../matlab/beamforming/dec08-middle.json) | AAL3297 (A163F2) | 7/12 | 138 | 16 | 11.6% | 13 |
| [Dec 8, +580 s](../matlab/beamforming/dec08-middle.json) | DAL2929 (A05410) | 1/12 | 31 | 0 | 0.0% | 0 |
| [Dec 8, +580 s](../matlab/beamforming/dec08-middle.json) | UAL2794 (A44657) | 12/12 | 375 | 9 | 2.4% | 9 |
| [Dec 9, 08:25:43](../matlab/beamforming/dec09-later.json) | AAL2814 (A082AC) | 0/12 | 0 | — | — | — |
| [Dec 9, 08:25:43](../matlab/beamforming/dec09-later.json) | ENY3429 (AA46CB) | 12/12 | 373 | 6 | 1.6% | 5 |
| [Dec 9, 08:25:43](../matlab/beamforming/dec09-later.json) | RPA4543 (A50192) | 0/12 | 0 | — | — | — |

In the 54 qualifying track-windows of 108 attempted, the steered
beam added 36 replies over 1613 unique single-channel replies (2.23%).
Including the 3285 baseline replies across all attempted windows gives
1.10%. MATLAB corroborated 32 additions with no matched single-channel decode.
Magnitude combining also recovered 13 additions. The beam alone missed
190 baseline replies in qualifying windows. Excerpts from the same session
share the antenna setup and may include related traffic.

Each December 8 excerpt consists of 1,000,000,000 bytes per channel from
`20261208T211731.461248969_rx1_and_rx2.tar.gz`, starting at byte 0 or
5,568,000,000 (580 s at 2.4 MS/s, four bytes per sample). The later December 9
pair is the CRC-verified ZIP member pair with start label `082543.330621876`
and end label `082727.497288543`. Checksum inconsistencies during the December 8 checks prompted new decodes
of both excerpts. Both channels of the middle excerpt were extracted with a second archive
reader and checked using `shasum -a 256` before and after the rerun. The
per-window outputs repeated. For the middle excerpt, the final independent
receiver check operated on read-only arrays backed by in-memory copies whose
hashes matched both archive byte ranges. Only runs matching the source byte-range hashes contribute
to the comparison. The per-excerpt reports include the sample
hashes, the executable hash, timestamped additional payloads and cross-checks.
Trial times and map fixes in each report are relative to that excerpt.

## One-second phase tracking

The replay now uses phase tracking for AAL2814 (A082AC) and RPA4543 (A50192) in the
08:25:43 excerpt. ENY3429 retains its measured fixed-phase result. On the two
tracked aircraft, all 24 original receiver-union counts, twelve-second pilot counts
and phase concentrations repeated on the archived samples. The table above records
the earlier fixed-phase experiment.

At each integer second, fit a straight line to the unwrapped RX2-minus-RX1 phases
of usable shared replies from that aircraft in the preceding three seconds. Exclude
the final millisecond before the boundary. Require at least three accepted pilots
and raw circular concentration of at least 0.6. Apply the predicted rotation at
each IQ sample for the next second. The alignment, channel noise scaling and C++
decoder settings are the same as the fixed-phase study. Report a six-second score
only when all six predictions qualify. The six fits in each replay row give the phase
at each second boundary in radians and its slope in radians per second.

| Aircraft | Replay windows scored | RX1 | RX2 | Either RX | Tracked beam | New over either | Missed from either |
|---|---:|---:|---:|---:|---:|---:|---:|
| AAL2814 | 12/12 | 366 | 348 | 376 | 378 | 4 | 2 |
| RPA4543 | 12/12 | 359 | 359 | 376 | 383 | 11 | 4 |

We also applied the same rule to the three adjacent paired members in the local
December 9 archive, restarting calibration at each member boundary. Across all
four 104.167-second excerpts, AAL2814 qualified in 28 of 48 windows and added
15 replies while missing 10. RPA4543 qualified in 33 of 48 and added 17 while
missing 26. RX1 plus RX2 contained 1,897 distinct replies in qualifying windows.
Keeping all three paths recovered 1,929. These excerpts follow the same two
aircraft in one session. The additional excerpts provide a check beyond the
replay interval used to explore the three-second predictor.

MATLAB independently decoded the exact payload and time of all 15 replay additions
on the combined IQ. It also decoded three of the RPA4543 additions on individual
IQ snippets. Across all four excerpts, MATLAB confirmed 31 of 32 additions on the
combined IQ. Six of the 32 decoded on individual MATLAB snippets. The C++ decoder
recovered none on the noise-scaled single-channel windows. The
[candidate checks](../results/phase-tracking/candidate-checks.csv) list each result.

[Window counts](../results/phase-tracking/windows.csv) include skipped intervals.
[Reply differences](../results/phase-tracking/reply-differences.csv) identify each
differing full-stream decode by exact DF17 payload and 12 MHz tick from the start
of its excerpt. A one denotes recovery on that path. The two single channels are
matched within 20 ticks, and comparison to the beam allows 2,400 ticks (200 µs)
for the same payload. [Input hashes and alignment](../results/phase-tracking/inputs.csv)
identify the four pairs and the decoder.

To reproduce the replay update, first run the fixed-phase and independent check
commands below to obtain the original report. Then run the following with the
08:25:43 IQ pair and the release decoder. Use the resulting checked report as
input to the RF measurement command below. For the other excerpts, omit
`--reference` and `--replay-output` and run the same candidate cross-check on the
tracking output.

```sh
python3 bench/coherent/track_phase.py "$RX1" "$RX2" "$DEMOD" tracked.json \
  --capture '2026-12-09T082543' --reference fixed-checked.json --replay-output merged.json
python3 bench/coherent/check_track_pass.py "$RX1" "$RX2" merged.json checked.json "$MATLAB" "$DEMOD"
```

## Recovering windows with sparse shared replies

Every one of the 35 skips above included a second with fewer than three usable
shared pilots. In 23 windows all six lookbacks had zero accepted pilots. In 15
windows neither individual receiver decoded the target during the window itself.
The [window ledger](../results/phase-tracking/sparse-windows.csv) gives the original
six pilot counts and the number of eligible seconds before and after the change.

Keep each earlier accepted phase fit. For a missing second, use earlier clean
DF17 payloads from either channel of the same aircraft to locate the recorded
burst on both channels. Sample each bit's two pulse slots, subtract the slots
and apply the decoded bit polarity. Average in 14 groups of eight bits. Search
five timing offsets over ±1 sample, requiring the coherent group power relative
to per-bit power, scaled by eight, to reach two on each channel. Require
cross-channel coherence ≥0.65 and phase disagreement between burst halves
≤0.35 rad. This checks for the decoded bit pattern even on the channel that
did not decode the whole message. Fit the accepted phases using the original
three-second lookback, three-pilot minimum and 0.6 concentration gate.

If that fails, the final fallback uses six seconds of union-timed bursts with
the original covariance gate. It requires at least five pilots. Fit all but the
last two, require the training observations to span a second with ≤20° RMS
error, and check both later predictions within 30°. The most recent check must
be within 1.5 s. Both fallbacks exclude the final millisecond before the
prediction boundary. No scored reply supplies its own steering weight.

| December 9 recording label | New AAL2814 windows | RX1 or RX2 | Beam additions | Beam misses | MATLAB beam matches |
|---|---:|---:|---:|---:|---:|
| 08:22:14.997 | 1 | 26 | 3 | 0 | 3 |
| 08:23:59.164 | 1 | 27 | 4 | 0 | 4 |
| 08:27:27.497 | 7 | 196 | 3 | 14 | 3 |

All nine needed the payload method. The original 61 window results repeated
exactly. RPA4543 gained no complete windows. Of the remaining 26 across both
aircraft, 19 had no eligible second and seven had one to five. The C++ decoder
recovered none of the ten additions on the equal-window individual channels.
MATLAB matched one addition on RX1 as well as the beam. In the newly qualified
seconds using payload pilots, 17 subsequently received shared bursts passed the
original phase-quality check. Their absolute prediction error had a median of
13.5° and a 90th percentile of 30.5°.
[Reply differences and candidate checks](../results/phase-tracking/sparse-replies.csv)

Four further 1000000000-byte windows per channel start at 0, 312, 624 and 936
seconds of the paired December 8 21:17:31.461 recording. Neither target ICAO
decoded in either full individual stream in those excerpts. We also ran the same
rule on the two aircraft with the most shared DF17 replies in the first 24 s of
each excerpt. The eight control tracks went from 72 to 76 scored windows out of
96. The four new windows contained 82 baseline replies, five MATLAB-confirmed
additions and 13 beam misses. The ledgers list those aircraft separately, with each member's
[IQ hashes and alignment](../results/phase-tracking/sparse-inputs.csv) and
[full-excerpt receiver counts](../results/phase-tracking/sparse-traffic.csv).

Use the following sequence on an extracted pair to reproduce a recovered-window
replay. Set TOOLS to the directory containing the original release decoder,
DEMOD to that decoder, and CARRIER to the carrier estimator. Use the capture
label in the ledger and pass the chosen ICAOs with `--tracks` for other aircraft. Each clip uses RX1 frames with their original
radio timestamps, including observed frames bracketing the measured windows.
The candidate and RF measurements come from the original paired IQ.

```sh
python3 bench/coherent/track_phase.py "$RX1" "$RX2" "$DEMOD" study.json --capture "$LABEL" --sparse-pilots
python3 bench/coherent/check_track_pass.py "$RX1" "$RX2" study.json checked.json "$MATLAB" "$DEMOD"
python3 bench/coherent/build_sparse_replay.py "$RX1" "$RX2" checked.json "$TOOLS" pass.json rx1.adsbrec
python3 bench/coherent/measure_pass.py "$RX1" "$RX2" pass.json "$DEMOD" pass-rf.jsonl --carrier "$CARRIER"
```

## AAL2814 at 08:27:27 · channel weighting

In the seven recovered windows RX1 or RX2 decoded 196 distinct replies.
Equal-weight steering returned 185, adding three and missing 14. RX2 decoded all
14 misses, and RX1 decoded none. Six overlapped a different Mode S message decoded
on RX1. For instance, at 67.251773 s, another DF17 began on RX1 about 68.8 µs
into the target message. A timing-cued read of the 112 payload bits at that
location had 0 errors on RX2, 20 on RX1 and 16 on the equal beam. Across all 14
misses, the equal beam had at least one such error on each, while RX2 read 11
exactly. Eight bursts passed the payload phase-quality check. Five of the eight
were within 30° of the prediction and one differed by 142°. These observations
support interference and unequal channel quality. The exact decoder rejection stage and the cause of each burst without
a decoded overlap remain unresolved.
[Per-burst diagnosis](../results/phase-tracking/082727-miss-diagnosis.csv)

We held the alignment, predicted phase, preceding noise floors, gain normalization,
decoder, message matching and bit-repair setting fixed. We decoded each entire
guarded window again, including the original equal beam. A 4:1 amplitude preference
for RX2 recovered 10 of 14. A 16:1 preference recovered 13, and 64:1 recovered
14. The 64:1 output is dominated by RX2. In the collision window at 66–72 s,
an RX2-only decode also recovered all six misses at the original and normalized
scales. Equal weighting alone retained the three original additions in the
16:1 and 64:1 comparisons.

The replay deduplicates the equal beam and four coherent sums, with 16:1 and
64:1 weights in each direction after noise normalization. A restored receiver
reply must match an existing individual full-stream decode by payload and time.
A further addition must also decode independently on the same weighted IQ in a
4,096-sample MATLAB excerpt, with all bits matching within 20 radio ticks.
Full-window comparisons allow 2,400 ticks for the same payload. The two
individual streams serve as controls for the weighted score.

| Scored set | Windows | Either RX | Equal beam | Receiver misses recovered | Further confirmed additions | Weighted beams | Receiver misses remaining |
|---|---:|---:|---:|---:|---:|---:|---:|
| AAL2814 target windows | 7 | 196 | 185 | 14 / 14 | 1 | 200 | 0 |
| Other windows on the same pair | 4 | 111 | 108 | 8 / 8 | 0 | 116 | 0 |
| Seven other paired excerpts | 31 | 891 | 893 | 22 / 23 | 4 | 919 | 1 |

MATLAB also matched 12 of the 14 restorations on the same weighted path.
The further target addition at 62.2216695 s was `8DA082AC584FB3BAB490D829CBA6`.
MATLAB decoded it on the RX2-heavy 16:1 combination and on an individual RX2
snippet. All three original additions remain in the equal branch. On the seven
other pairs, the one remaining miss was DAL2929 at 83.8290815 s in the December 8
21:27:55 excerpt. One further full-window candidate lacked same-weight MATLAB
confirmation and is excluded from the replay score.

The moderate 4:1 experiment covered all 146 previously qualifying aircraft-windows
on eight pairs. For the stronger weights, we used all 13 newly qualified windows
plus the first and last previously qualified window per aircraft per excerpt
where available. The table separates the development pass from other time
windows sharing its IQ and from the other seven pairs. The original decoder
reproduced the archived payloads and timestamps for RX1, RX2 and the equal beam.
[Window results](../results/phase-tracking/weight-validation.csv),
[reply identities and independent checks](../results/phase-tracking/weight-replies.csv),
[4:1 comparison](../results/phase-tracking/weight-four-to-one.csv).

To reproduce a weighted replay, use the full study produced by `track_phase.py`
as REFERENCE, including its per-reply baseline. The stronger-weight validation
can also run on that entire study. Repeat the first two commands with RATIO
set to 16 and 64. Provide the recorded pass to the last command alongside its
existing RF sidecar. It publishes updated counts and rebinds the original
equal-weight RF observations to the augmented report.

```sh
python3 bench/coherent/check_beam_weights.py "$RX1" "$RX2" "$REFERENCE" "$DEMOD" "weight-$RATIO.json" --ratio "$RATIO"
python3 bench/coherent/verify_beam_weights.py "$RX1" "$RX2" "$REFERENCE" "weight-$RATIO.json" "$MATLAB" "checked-$RATIO.json"
python3 bench/coherent/merge_beam_weights.py "$REPLAY" output checked-16.json checked-64.json
```

## Reproduce

Use the two CRC-verified members ending in
`20261209T082214.997288543_20261209T082359.163955209_rx{1,2}.dat` from
`20261209T082030.830621876_video_three_hours_rx1_rx2_and_midway_cam-selected.zip`.
The archive SHA-256 is
`e045dd162033a11c29f3e12e7e25d6f0575ce6cf4097f19c81eba0398870f5b0`.
The [checked report](../matlab/beamforming/recorded-pass.json) includes both raw
member hashes, the decoder executable hash, per-window settings, additional
payloads and their 12 MHz timestamps. Times are seconds from sample zero of
this pair. The filename supplies the recording label.

The browser simulator and comparison of saved results require no local MATLAB installation.
Regenerate a primary report with Python, NumPy and the release tools. The
second command independently checks candidate excerpts using the MATLAB receiver.
Set RX1 and RX2 to the extracted members and MATLAB to the MATLAB executable.

```sh
python3 bench/coherent/track_pass.py "$RX1" "$RX2" core/build/release/tools pass.json \
  --capture 'December 9, 2026 · 08:22:14.997 recording label'
python3 bench/coherent/check_track_pass.py "$RX1" "$RX2" pass.json checked.json \
  "$MATLAB" core/build/release/tools/adsb-demod
```

## Selection and controls

Decode both complete individual channels with weak-bit repair disabled. Select
the three ICAOs with the most shared DF17 bursts during seconds 0–24 among
aircraft with a position above 1,000 ft in that interval. Use the median time
difference of common calibration bursts to align RX2 to RX1. The original
excerpt had 1,967 such bursts and a rounded offset of zero samples. Each
report records its own anchor count and offset. For each subsequent six-second window, estimate a
receive phase from the preceding 12 seconds of clean shared target replies.
The burst covariance gate rejects low coherence and inconsistent phase within
a burst. Require at least three accepted pilots and a circular mean resultant
length of 0.6 or more. Freeze the phase and channel noise scaling before the
test interval. Concurrent track trials share the same two receiver streams.

Compare single-channel decodes, their union, magnitude combining, the
phase-steered beam and its 180° opposite. The union consolidates identical
payloads within 20 Beast ticks. To count a beam addition, exclude any matching
payload anywhere in the full single-channel streams within 200 µs. Keep both
baseline and beam outputs when assessing supplemental recovery. All paths use
the same C++ demodulator with repair disabled.

For each addition, check the windowed, noise-scaled single-channel C++ runs.
Also check the independent MATLAB preamble/sequence receiver without bit
repair on 4,096-sample excerpts from the beam and from each channel. Match
all 112 bits and timing within 20 ticks. The excerpt locations come from the
candidate list. The second receiver only sees IQ. These checks reuse the
recorded samples. Independent RF ground truth and surveyed array geometry
are unavailable. The applied phase follows each track's received signal and
can include multipath and hardware phase. Absolute beam azimuth is uncalibrated.

## Per-reply RF evidence

The updated December 9 08:25:43 replay includes 1,146 DF17 events across the three
aircraft during seconds 24–96. Each event carries the full payload, 12 MHz
RX1-aligned radio tick, individual decoding channels or beam-addition label,
three SNR estimates in dB, and the quality-gated RX2-minus-RX1 phase.
Both channels recorded IQ on one physical Pluto+. The decoding label refers
to the C++ full-stream controls. A beam addition has its separate MATLAB checks
in the pass report. [Event data](../matlab/beamforming/dec09-later-rf.jsonl)

| ENY3429 comparison over 12 windows | Result |
|---|---:|
| Baseline union plus beam additions | 373 + 6 |
| Replies with usable SNR on RX1 / RX2 / beam individually | 188 / 235 / 183 |
| Replies with all three estimates | 143 / 379 |
| Median RX1 / RX2 / beam on those same 143 replies | 30.55 / 23.73 / 31.41 dB |
| Median of beam minus the stronger channel on each matched reply | +1.61 dB |

The matched set excludes all six additions because each had an unreliable beam
noise window. The gain describes this quality-selected subset. The estimator
includes any overlapping traffic during the burst. It estimates receiver-output
SNR under an additive-noise assumption and cannot isolate a colliding aircraft.

Regenerate the sidecar from the two uncompressed IQ members and the decoder
identified by SHA-256 in the report. The program repeats both individual decodes
with repair disabled and verifies every window's baseline union count. Build the current
`adsb-carrier` target alongside the decoder, or supply its path with `--carrier`.
Repeat with each recording's checked report and matching IQ pair to regenerate
its sibling `-rf.jsonl` file.

```sh
python3 bench/coherent/measure_pass.py "$RX1" "$RX2" \
  bench/matlab/beamforming/dec09-later.json core/build/release/tools/adsb-demod \
  /tmp/dec09-later-rf.jsonl
# The header identifies the local carrier executable. Compare measurements
# independently of build-specific executable hashes.
diff <(tail -n +2 /tmp/dec09-later-rf.jsonl) <(tail -n +2 bench/matlab/beamforming/dec09-later-rf.jsonl)
```

In **Recorded aircraft passes**, select a reply to see which channels independently
decoded its payload, the burst SNR on each path, and the received carrier on
each channel with a matched fit. One Pluto+ recorded both IQ streams. The beam
and magnitude paths are derived from those streams. Carrier fitting uses
`adsb-carrier --payload` on each channel. A fit requires the same DF17 payload
and a unique fit within 20 ticks of the expected channel time (1.67 µs).
The nominal tuning center, 1,090,000,000 Hz, plus the signed fitted offset gives
the displayed carrier estimate. These recordings have no verified oscillator
correction. Doppler also contributes to the estimate.

Each six-second track window reports per-path means, sample standard deviations
(n − 1) and counts for SNR in dB and received frequency in Hz. The standard
error of one burst fit is a separate measurement. All finite matched fits
contribute to the window statistics. The high-confidence count uses the carrier
study's coherence ≥ 0.9 and fit SE ≤ 300 Hz thresholds. An unavailable SNR or
carrier fit leaves the independent decode attribution intact.

At 2.4 MS/s the estimator averages complex power over all 288 samples of the
120 µs DF17, starting at the sample nearest the timestamp. For each path it
estimates local mean noise as median squared magnitude divided by ln(2) in
the 320 samples preceding a 19-sample pre-burst gap. Each of four 80-sample
guard blocks must have a floor within a factor of two of the preceding
second's reference on that path (every eighth sample). It reports
`10 log10((burst power − noise power) / noise power)` for positive excess.
The beam uses the stored RX2 phase rounded to 0.01°, the trial's frozen
noise scaling and aligned IQ. Its guard and reference are measured after
combining, including channel noise correlation. For a tracked reply, the beam guard uses the changing phase law and the prior noise reference uses the phase at the reply. Unscored windows have
individual-channel measurements only.

### Survey input for bearings and paths

Pass `--beam-site SURVEY.json` when staging the managed dashboard. The staged
dashboard serves the supplied survey with the pass report. The repository
has no verified December 9 survey. Omitting the survey leaves bearings and paths
unavailable. The JSON object accepts these fields.

| Field | Meaning |
|---|---|
| `inputs` | Both December 9 raw IQ SHA-256 strings from the report, in RX1, RX2 order. |
| `source` | Survey identifier and date, channel identities, and source of the aircraft altitude correction. |
| `rx1` | RX1 antenna phase center as [latitude °, longitude °, WGS84 ellipsoid height m]. |
| `baroToEllipsoidOffsetM` | Documented local correction added to aircraft barometric altitude in meters. Aircraft heights and the resulting paths remain approximate. |
| `baselineEnuM` | Vector from RX1 to RX2 as [east, true north, up] in meters. Required for calibration. |
| `calibration` | Optional object with reference aircraft `icao` and `interval` [start, end) in excerpt seconds. Select a known clear reference pass with reliable ADS-B fixes and an unchanged array. |
| `reflector` | Optional horizontal plane with a survey `source`, height `upM` relative to RX1 (negative), and finite `eastM` and `northM` [min, max] bounds in local meters. |

For calibration, reference directions come from the surveyed site to the
reference aircraft's interpolated fixes. The fit uses shared decodes with
usable individual SNRs and coherent burst phases. At 1090 MHz it subtracts
the predicted geometric phase (2π times the baseline projection in wavelengths)
from the measured RX2-minus-RX1 phase and averages the residual on the unit
circle. At least three pilots and a resultant length of 0.9 are required.
Only a different aircraft after that interval can display calibrated candidates.
The solution uses ADS-B elevation and retains front/back and phase-wrap
alternatives. Compare these with the separately displayed ADS-B azimuth.
Concentration measures pilot consistency. A stable reflection can bias the fit.
[Array geometry](https://www.analog.com/en/resources/analog-dialogue/articles/phased-array-antenna-patterns-part1.html)

At each measured reply the viewer brackets the aircraft position with fixes
at most five seconds apart. The direct ray runs from RX1 to that position.
The optional single-bounce model mirrors RX1 through the surveyed horizontal
plane and accepts a specular point inside the specified footprint. It reports
the geometric lengths and excess travel time at the speed of light. The white
direct line and orange reflected line assume clear straight segments. They
omit obstruction, material loss, diffraction, and refraction. Confirming a
field echo requires independent delay or phase evidence.

### Inferring the RX1-to-RX2 direction from aircraft

We tested the approximate ten-foot antenna spacing on the December 9 08:25:43
excerpt. Both original channels and the decoder matched the saved hashes. We
used the supplied receiver-site point, treated its altitude as an ellipsoid
height, and applied zero correction to aircraft barometric altitude. The
vertical datum and antenna phase-center offsets remain unverified.

Start with exact-payload DF17s shared within 20 Beast ticks during seconds
24–96. Require a valid burst phase, at least 10 dB with clean local noise on
each channel, an airborne track bracketed by fixes within five seconds, and
at least eight eligible replies per aircraft. All eligible aircraft took part.
Reserve ENY3429 and every ICAO divisible by four before fitting. The training
set had 1,883 bursts from 25 aircraft. The holdout had 904 bursts from ten
different aircraft in the same recording.

Each model predicts RX2-minus-RX1 phase from the projection of the directed
baseline onto the WGS84 sightline at 1090 MHz, plus one hardware offset.
Maximize the circular concentration of residual phase, giving each training
aircraft equal total weight. Search azimuth in 3° steps. The flexible search
also covers elevation from −90° through +90° in 4° steps and seven lengths
from 90% to 110% of the reported spacing. Refine 24 separated grid peaks by
bounded numerical optimization. Freeze the vector and phase offset before
scoring. The control is one constant circular-mean phase learned with the
same training weights. An independent synthetic control recovers an injected
vector and predicts phases on unseen directions.

| Training fit | RX1→RX2 azimuth | Tilt | Length | Train concentration | ENY3429 phase error | Ten-aircraft phase error |
|---|---:|---:|---:|---:|---:|---:|
| Constant phase | — | — | — | — | 46.6° | **77.8°** |
| Level, exact nominal length | 195.4° | 0° | 3.048 m | 0.336 | **44.0°** | 110.5° |
| Free tilt and length | 168.8° | +29.8° | 3.270 m | 0.413 | 86.6° | 88.0° |

Errors are median absolute wrapped **phase** differences. The last column
is the median of the ten aircraft medians. ENY3429 contributed 154 replies
with phase inside the selection gates. For the level fit, a competing
166.1° orientation attained training concentration 0.307. Repeating the
search on a 2° angular grid retained the winning fits. Moving the aircraft
altitude correction by ±100 m gave ten-aircraft errors of 110.1–110.4° for
the level fit and 83.9–91.4° for the flexible fit. Neither model established
a transferable absolute orientation. The replay retains the measured
track-steering phases. These fitted vectors remain experimental.

For the same six ENY3429 beam additions, straight geometric rays from the
reported site point ranged from 20.49 to 15.17 km, corresponding to modeled
one-way times of 68.34 to 50.61 µs. ADS-B look azimuths ranged from 271.3°
to 271.6° true. These times are computed from distance. No synchronized
transmit-time measurement or surveyed reflection surface was available.
Use the local site JSON described above without a calibration or reflector
entry to display the direct ray during playback. The direct-path export
contains the exact site coordinates and aircraft endpoints.

Reproduce with NumPy, SciPy, the release tools, and the private site JSON:

```sh
report=bench/matlab/beamforming/dec09-later.json
python3 bench/coherent/fit_pass_array.py "$RX1" "$RX2" core/build/release/tools \
  "$report" "$SITE" /tmp/baseline-fit.json
node bench/coherent/export_pass_paths.mjs "$report" "$SITE" AA46CB /tmp/direct-paths.geojson
```

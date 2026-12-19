# December 14 three-receiver recording

The archive `20261214T192114.916818175_3rx_4kvideo_helicopters-selected.zip`
contains three IQ streams. The full RX1/RX2 replay uses RX1 for the map and
both channels for RF measurements. The RTL-SDR replay has its own sample
clock. Choose a prepared recording under **Replay and labs → Import recording**.
[Preparation commands](RECORDINGS.md#open-a-large-local-capture-on-the-dashboard)

| Input | IQ format at 2.4 MS/s | Duration (s) | Mode S frames | Distinct DF17 replies |
|---|---|---:|---:|---:|
| RX1 | sc16q11 | 288.58 | 153,392 | 27,160 |
| RX2 | sc16q11 | 288.58 | 127,046 | 24,696 |
| RTL-SDR | cu8 | 288.25 | 35,547 | 4,965 |

The paired capture lasts 4 min 48.58 s. The raw files had no metadata sidecars. Sample widths follow the Pluto and
RTL-SDR conventions and sample distributions. Matching the unique DF17
payloads supports the common nominal rate. The independent RTL-SDR radio clock
was about 350 ms behind RX1 and drifted during the recording.

## RF measurements and rotorcraft

Across the full paired capture, 7,110 unique shared payloads established a
zero-sample median delay. The individual-channel union contained 37,308
distinct DF17 replies from 134 aircraft. Both receivers decoded 14,548 of
those replies. Seventy-one aircraft had airborne fixes in the RF report.
Prior shared phase pilots supported steered SNR estimates for 13,070 replies.
On the 11,960 replies with usable SNR on all three paths, the median steered
gain over the stronger individual channel was 1.36 dB. Carrier fits in the
full reports give offsets relative to the receiver oscillator.

Two aircraft declared ADS-B emitter category A7 (rotorcraft). N4174L
(`A4F110`) supplied 498 paired-union replies, 202 fixes and 57 beam SNR
estimates. N145MC (`A0B659`) supplied 260 replies, 107 fixes and 51 beam
SNR estimates. Both also appeared in the independent RTL-SDR decode.
The ZIP supplied no video, surveyed antenna positions or phase calibration
for an absolute bearing.

## Measured beamforming replay

Choose **Beamforming pass → Dec 14 · 19:21:14** to replay three aircraft
selected by shared traffic and airborne fixes in the first 24 seconds. The
pass uses the first 100 seconds of each Pluto stream. Twelve six-second
windows per aircraft cover IQ seconds 24–96. SWA1072 and ENY4017 used a
fixed phase per window. UAL1398 used one-second phase updates in its 11
eligible windows.

| Track | Scored windows | Either receiver | Equal-weight beam | Additional | Missed from either receiver | Additional reproduced by MATLAB on the beam only¹ |
|---|---:|---:|---:|---:|---:|---:|
| SWA1072 | 12/12 | 224 | 229 | 11 | 6 | 11 |
| UAL1398 | 11/12 | 289 | 300 | 21 | 10 | 20 |
| ENY4017 | 12/12 | 249 | 247 | 15 | 17 | 11 |

¹ MATLAB decoded all 47 additions on combined IQ. For 42, neither the
individual-channel MATLAB snippets nor the matched C++ single-channel windows
recovered the reply. The additional 47 are relative to the full individual
C++ decodes. Four SWA1072 additions also matched the independent RTL-SDR by
exact payload within 10 µs after clock correction. For that check, alternating
time-ordered unique shared RX1/RTL payloads supplied the fit and holdout
sets. A linear fit on 816 training inliers matched 820/824 held-out payloads
within 10 µs.

The weighted replay combines the equal-weight output with 4:1 and 16:1
amplitude weighting toward either channel. Across 35 scored windows it
restored 31 of the 33 receiver-union replies missed by equal weighting. It
added five further MATLAB-confirmed replies (two UAL1398, three ENY4017).
The union of both receivers and the beam paths therefore contains 814
target replies across those windows, including 52 beyond the 762-reply
individual-channel union. [Per-window report](../matlab/beamforming/dec14-192114.json)
and [per-reply RF measurements](../matlab/beamforming/dec14-192114-rf.jsonl).

To reproduce the pass, extract the first 960,000,000 bytes from each Pluto
stream. Their SHA-256 hashes are recorded in the pass report. Run
`track_pass.py`, then `track_phase.py --sparse-pilots --tracks ABADD6 AC55F3 A3C21A`
with the fixed report as `--reference` and the combined result as
`--replay-output`. Use the same capture label for both. Check the combined
report using `check_track_pass.py` and run `measure_pass.py` on that checked
report. Run `check_beam_weights.py` with ratios 4 and 16 and verify each
using `verify_beam_weights.py`. Feed the checked pass, its RF JSONL and the
two verified weight studies to `merge_beam_weights.py`.
[Commands and measurement method](TRACK_PASS.md).

## Six-second Kalman forecasts

The endpoint scorer compared the live dashboard models against later decoded
positions. Values are hits within 100 horizontal metres divided by eligible
forecasts. Rows are separate receiver observations of overlapping traffic.

| Receiver | Lower course change, CV | Lower course change, turn-aware | Higher course change, CV | Higher course change, turn-aware |
|---|---:|---:|---:|---:|
| RX1 | 161/162 | 161/161 | 17/31 | 26/31 |
| RX2 | 156/157 | 156/156 | 19/29 | 24/29 |
| RTL-SDR | 27/27 | 26/26 | 4/5 | 5/5 |

The recording supported four, five and four surface forecast trials,
respectively. Its duration is shorter than the five-minute scoring horizon.
The RX1 Beast file matches the previously documented December 14 replay, so
these results reuse that session. All three ADSBREC files passed the map
replay verifier with one client connected from the beginning and another
joining halfway through. [Endpoint scorer](../../core/bench/score_endpoint_probability.mjs)
and [earlier RX1 replay](../results/kalman-forecast-pilots/map-timeout.md).

## Helicopter replay results

Choose **Dec 14 · N4174L and N145MC** in the dashboard’s beamforming pass
selector. The RX1 map replay contains only these two aircraft. Each aircraft’s
recorded-pass view includes receiver-specific Kalman trials and the paired
Pluto measurements. [Open N4174L](http://127.0.0.1:8001/?lab=recorded&recording=dec14-helicopters&track=A4F110)
or [open N145MC](http://127.0.0.1:8001/?lab=recorded&recording=dec14-helicopters&track=A0B659).

Each helicopter had 44 complete six-second beam windows from IQ seconds 24
through 288. Only windows with sufficient prior phase evidence contributed
to the counts below. The combined result counts each reply once across equal
weighting and 4:1 and 16:1 amplitude weighting toward either channel.

| Aircraft | Scored windows | Either receiver | Equal beam | Receiver replies restored by weighting | Further weighted additions | Combined result |
|---|---:|---:|---:|---:|---:|---:|
| N4174L | 13/44 | 327 | 280 | 55 | 3 | 338 |
| N145MC | 6/44 | 134 | 132 | 9 | 2 | 143 |

All 461 receiver replies were retained. MATLAB reproduced all 15 equal-beam
additions on combined IQ and the five further additions at a matching weight.
For forecasts, RX1 supplied two standard constant-velocity endpoints and one
turn-aware endpoint for N4174L. RX2 and RTL-SDR each supplied three for each
model. All were within 100 m at six seconds. For N145MC, no cutoff met the
standard course-change criteria. Three RX1 cutoffs had enough position history
to compare both models separately. Constant-velocity errors were 34.2, 33.7
and 65.2 m. Turn-aware errors were 31.1, 21.3 and 24.2 m. Receiver trials
overlap in flight time.

To reproduce, use both **full** Pluto files with the pass and phase scripts
above, specifying `--full-span --tracks A4F110 A0B659` on each. Apply the
same verification and weight studies. For each receiver JSONL and ICAO, run
`node core/bench/score_endpoint_probability.mjs --aircraft-json ICAO RECEIVER.jsonl`.
The report stores the input decode digest, forecast times and endpoint errors
for each receiver. [Helicopter report](../matlab/beamforming/dec14-helicopters.json)
and [RF measurements](../matlab/beamforming/dec14-helicopters-rf.jsonl).

## Input checksums

All three extracted files matched their ZIP members byte for byte and passed
member CRC verification. SHA-256 digests are listed in archive member order.

| File | SHA-256 |
|---|---|
| ZIP | `e5c83a3a8ca7c7178106d0d9874ae2a0db285f6c5be892634c7400f4b641b2c9` |
| RTL-SDR | `d5c1180f9856758d60d079c401755b707dff4b8750526828398e903f360e404d` |
| RX1 | `1e2156a710a18fae5b46ab7c4800d103c0282d09252ce31d4462266203dce357` |
| RX2 | `4b55bab5b0e1aa815e0d969615b30d7040733e5e2ac665f984ab1395fc72234b` |

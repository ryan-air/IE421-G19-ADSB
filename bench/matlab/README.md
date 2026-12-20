# MATLAB ADS-B Generation, Reception and RF Studies

MATLAB can generate a synthetic radio recording or decode an existing one.
The two steps can run independently. Choose the path that matches your experiment.

| Goal | Start here | Requirements |
| --- | --- | --- |
| [Analyze a shared MATLAB waveform](../iq-gui/USER_GUIDE.md#import-a-recording) | Import both SigMF files in the Workbench | Python and the C++ tools |
| Compare C++ and MATLAB generators | [Fixed schedules, seeded traffic and recovery](../iq-gui/GENERATOR_COMPARISON.md) | C++ tools and either saved MATLAB recordings or base MATLAB for fresh generation |
| Generate IQ in the browser | [IQ Workbench user guide](../iq-gui/USER_GUIDE.md#enable-matlab) | Base MATLAB, Python and the C++ tools for decoding |
| Generate IQ from MATLAB code | [Waveform generator](WAVEFORM_GENERATOR.md) | Base MATLAB for standalone generation |
| Decode the same recording with two receivers | [First comparison](#first-comparison) | C++ tools, MATLAB, Communications Toolbox and the MathWorks example helpers for the stock receiver |
| Test timing and payload recovery | [Study receiver profiles](RECEIVER_ANALYSIS.md#improved-receiver-profiles) | Base MATLAB and a 2.4 MS/s SigMF pair |
| Explore how steering changes array response | [Beamforming Lab](../group05/README.md#beamforming-lab) | Open the staged dashboard or run `addpath('bench/matlab'); beamformingLab` from the project root in MATLAB |

The workbench accepts an aircraft count or a schedule of individual replies.
Its MATLAB generator models Doppler, reflections, Earth curvature, refraction and
optional terrain loss. Both generators write a SigMF recording with transmission
truth. To compare receivers, give each one the same recording. The MATLAB
runner accepts a callback for a custom MATLAB or Simulink receiver.

The [receiver analysis](RECEIVER_ANALYSIS.md) attributes the measured gap by
stage and tests alternate preamble gates and timing retries on the same IQ.
The [offline A/B diversity study](../../REPRODUCING.md#offline-ab-iq-diversity)
uses this receiver to cross-check additional frames found by combining two
aligned IQ channels before decoding.

On the [December 14 helicopter passes](../coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows),
the [geometry check](../coherent/recover_geometry.py) used our
[`preambleStudyReceiver`](preambleStudyReceiver.m) with sequence detection
enabled and bit repair disabled. It compared exact DF17
payloads within 20 ticks of the 12 MHz clock on 4,096-sample excerpts.
Across both passes, MATLAB decoded all 62 full-pass additions on the same
combined samples. One of the original 20 also decoded on RX2 in MATLAB.
The [RF statistics](../group05/README.md#full-pass-rf-statistics) give the
per-channel SNR and carrier measurements.

MathWorks provides a [Communications Toolbox ADS-B receiver example](https://www.mathworks.com/help/comm/ug/airplane-tracking-using-ads-b-signals.html)
and a [packet-based ADS-B transceiver example](https://www.mathworks.com/help/soc/ug/ADSB.html).
The receiver example accepts captured complex baseband and provides raw bits,
CRC status and reception time. The transceiver example shows packet generation
using a software model with a hardware deployment path. Its aircraft-count parameter sets a packet rate. This harness uses the project's scenario generator for
multi-aircraft motion, propagation, overlapping replies and per-message truth.

## Automated tests

The MATLAB tests are optional on developer machines. The [standard analytics
checks](../../SETUP.md#analytics-checks) run without MATLAB. GitHub Actions
runs this suite separately on a hosted runner.

To run the suite locally, start MATLAB R2025b in the project root and run

```matlab
addpath('bench/matlab');
results = runtests('bench/matlab');
assert(numel(results) >= 7, 'Expected all seven ADS-B tests.');
assertSuccess(results);
```

[TestAdsb](TestAdsb.m) exposes seven standalone functions to the MATLAB
test runner. The first six exercise IQ generation and reception. The
collision test also needs Optimization Toolbox and DSP System Toolbox.
The [GitHub workflow](../../.github/workflows/analytics.yml) installs both
and Signal Processing Toolbox. For the separate steering check, run
[`testBeamformingLab`](testBeamformingLab.m) after adding the same path.

### Check MATLAB waveforms with C++

The same job renders two nine-message schedules in MATLAB and feeds both
recordings through the Workbench importer with MATLAB disabled. It requires
at least six matches for **Scheduled collisions**, seven for **Radio horizon**
and zero unmatched outputs in each. These are regression checks for the
fixed schedules. To repeat them with a release build and MATLAB on your path,
run these commands from the repository root.

```bash
iq=$(mktemp -d)
python3 bench/iq-gui/check_matlab.py "$iq"
matlab -batch "addpath('bench/matlab'); runAdsbScenarioSigmf('$iq/collisions.json','$iq/collisions'); runAdsbScenarioSigmf('$iq/horizon.json','$iq/horizon')"
python3 bench/iq-gui/check_matlab.py "$iq" --verify core/build/release
```

The last command works independently with the two generated pairs. It needs
`adsb-demod` for decoding and uses `adsb-beast-import` for replay export.

## First comparison

From the repository root, after building the release preset:

```sh
mkdir -p core/build/matlab-comparison
core/build/release/tools/adsb-iqsynth -o core/build/matlab-comparison/busy \
  --aircraft 150 --duration 10 --seed 421 --rate 2400000 --format cu8 --tail 1
core/build/release/tools/adsb-demod core/build/matlab-comparison/busy.sigmf-meta \
  --beast core/build/matlab-comparison/busy.ours.beast
```

Open the MathWorks receiver example from the documentation so MATLAB has local
copies of its helpers and `defaultinputsADSB.mat`. In R2025b, use
`openExample('comm/AirplaneTrackingUsingADSBSignalsExample')`. From the
example directory, run the following with an absolute path to the repository:

```matlab
repo = '/absolute/path/to/adsb';
addpath(fullfile(repo, 'bench', 'matlab'));
receiver = mathworksReceiver(pwd);
base = fullfile(repo, 'core', 'build', 'matlab-comparison', 'busy');
count = decodeSigmf([base '.sigmf-meta'], [base '.matlab.beast'], receiver)
```

The adapter uses the example's captured-signal configuration and replaces its
sample source with the SigMF file. It takes CRC-passing packets from the PHY,
before aircraft parsing and display. The settings helper may download the
example recording during initialization. The adapter deliberately uses the
example's 2.4 MS/s input rate and lets its PHY do the interpolation. Use
`testDecodeSigmf` to exercise file I/O and packet export with a fake receiver
without the toolbox.

Score just DF17 first, using the same format scope for both receivers:

```sh
cd core/build/matlab-comparison
python3 ../../scripts/iq-score.py busy.sigmf-meta busy.ours.beast --df 17 --json
python3 ../../scripts/iq-score.py busy.sigmf-meta busy.matlab.beast --df 17 --json
```

Compare counts by clean/collided and SNR band, unmatched detections, and
timestamp error after aligning each decoder's constant offset. Record the
MATLAB release and example revision used. For a third implementation, capture
pinned readsb's Beast output using the file-input settings in
[`check-demod.sh`](../../core/scripts/check-demod.sh) and score it with the same
DF scope.

## Scenario matrix

Start from the same seed and change one factor per run. Reuse the same
recording across all receivers. The generator varies position and altitude
across aircraft. Its atmospheric model is effective-Earth-radius refraction
and radio-horizon loss.

| Scenario | Generator flags relative to the pilot | Compare |
|---|---|---|
| Busy / overlap | `--aircraft 600` | Recall for clean and overlapped replies |
| Weak | `--noise-figure 22` | Recall across SNR bands |
| Multipath | `--ground-reflection 0.7 --reflector 40.06,-88.25,250,6` | Echo copies and timing |
| Aircraft antenna | Compare `--tx-antenna bottom` and `--tx-antenna top` with the same seed, range and `--tx-shadow` | Decode behavior as the aircraft antenna changes direct and reflected signal strength |
| Radio horizon | `--max-range 200 --k-factor 1`, then `--k-factor 1.333` with the same range | Decode behavior under different refraction assumptions |
| Doppler control | Compare defaults with `--no-doppler` | Decode agreement with and without geometry-derived Doppler |
| Frequency estimator | Vary `--tx-offset-sd`, `--tx-drift-sd`, `--tx-jitter-sd`, and receiver `--lo-drift` | Estimation error against known offsets and drift using `adsb-carrier` |

The frequency row exercises the method, including Doppler and receiver-error
removal. Estimating stability by aircraft type requires real IQ and aircraft
type metadata. See the [carrier study procedure](../../REPRODUCING.md#transponder-carrier-frequency-study-method).

## Measured comparison

MATLAB R2025b Update 7, Communications Toolbox 25.2, and `adsb-demod` from
`af48290`. The pilot used 20 aircraft and 3 seconds of traffic. The remaining
cases used 6 seconds of traffic, 150 aircraft unless specified, and the flags
in the scenario matrix. Every case used seed 421, 2.4 MS/s `cu8`, and a
1-second tail. The table counts matched DF17 messages out of the rendered
truth, including weak and overlapping frames.

| Scenario | DF17 truth | adsb-demod matched | MathWorks matched |
|---|---:|---:|---:|
| Pilot | 234 | 211 | 195 |
| Baseline | 3,417 | 2,746 | 2,571 |
| Weak | 3,316 | 373 | 197 |
| Multipath | 3,417 | 1,801 | 1,526 |
| Horizon, k = 1 | 2,635 | 1,995 | 1,810 |
| Horizon, k = 1.333 | 2,940 | 2,358 | 2,064 |
| Doppler disabled | 3,417 | 2,748 | 2,570 |
| Busy, 600 aircraft | 13,615 | 7,614 | 6,564 with expanded capacity |

The stock MathWorks example stopped on the busy case when the candidate count
exceeded its 45-slot buffer. For the busy value in the table, construct the
adapter with `mathworksReceiver(exampleDir, 180)`. This changes the candidate
buffer capacity while leaving the example's detection logic and frame size
in place. Other rows use the default adapter.

The largest absolute MathWorks timestamp residual after fitting a constant
offset was 0.36 samples or less outside the multipath case, where it reached
2.60 samples. In the multipath case the scorer counted 10 unmatched DF17
outputs from `adsb-demod` and two from MathWorks. These are synthetic waveform
results on one seed. The horizon settings change which frames are rendered,
so their recall denominators differ.

## Real IQ comparison

On the first 60 seconds of the supervisor's [November 30 IQ recording](../../REPRODUCING.md#november-30-real-iq-results),
the stock MathWorks example in MATLAB R2025b matched 3,897 of readsb's
5,218 DF17 frames (74.68%). C++ matched 5,126 (98.24%). Of the readsb
frames, 3,885 matched both receivers, 1,241 matched only C++, 12 matched
only MATLAB, and 80 matched neither. These are readsb-relative counts on
one window.

For this run, the first 144,000,000 complex samples were converted from
little-endian SC16Q11 to SigMF `cf32_le` for MATLAB. Divide each signed
I and Q word by 2048, write the values as interleaved little-endian
float32, and set `core:sample_rate` to `2400000`. Use `decodeSigmf` and
the default `mathworksReceiver` shown above. Pass the resulting Beast
file to `compare-iq.py --matlab-beast` with the original SC16Q11 capture
and `--start 0 --duration 60`. A window with no readsb DF17 frames has
an undefined MATLAB recovery rate. MATLAB-only DF17 frames are still counted.

### Real-capture diagnostics

The diagnostic adapter in MATLAB R2025b Update 7 reproduced the stock
Beast output byte for byte. Of the 1,321 readsb DF17 frames MATLAB missed,
1,064 fell in readsb's lowest signal-byte band (0–15). The matching window
was four input samples (1.67 µs) after clock alignment.

| Stage at the expected arrival | Missed DF17 frames |
|---|---:|
| Selected a correlation peak within the window, but it failed the 16-chip preamble check | 725 |
| Selected no correlation peak within the window | 134 |
| Accepted the preamble, then rejected the payload on CRC | 439 |
| Accepted the preamble, then read an unsupported downlink format | 23 |

Of the 439 CRC rejections, 297 decoded payloads differed by one bit from
the corresponding readsb payload. C++ recovered 97.05% of readsb's DF17
frames on this window with weak-bit flips disabled.

Two separate experiments on local copies of the example measured the
effect of changing its preamble search. Permitting one of the 16 chips
to disagree raised recovery to 4,233 of 5,218 (81.12%). It also raised
the count of MATLAB outputs without a readsb match from 313 to 411.
Keeping the stock preamble test and trying a second peak outside an
8 µs radius of the strongest peak raised recovery to 3,929 (75.30%).
Both experiments used the same first minute. The extra MATLAB outputs
need independent ground truth to assess their validity.

## Where MATLAB loses DF17 messages

`mathworksDiagnosticReceiver` calls the same interpolation, synchronization
and bit parser helpers as the stock example and logs every accepted preamble
with its candidate time, parsed format, payload and CRC status. It reports
candidate overflow explicitly. Keep one adapter per recording and clear it
after decoding to close the log.

```matlab
diagnostic = mathworksDiagnosticReceiver(pwd, [base '.candidates.csv']);
decodeSigmf([base '.sigmf-meta'], [base '.diagnostic.beast'], diagnostic);
clear diagnostic
```

From the repository root, replace `BASE` with the same capture path:

```sh
python3 core/scripts/iq-score.py BASE.sigmf-meta BASE.diagnostic.beast --df 17 --json > BASE.score.json
python3 bench/matlab/scoreCandidates.py BASE.sigmf-meta BASE.score.json BASE.candidates.csv
```

The scorer aligns the receiver clock using the Beast score. It pairs each
truth message with at most one candidate within four input samples
(1.67 µs at 2.4 MS/s), preferring exact, CRC-passing payloads. It reports
success, CRC rejection, unsupported parsed format, a different CRC-passing
payload, or no on-time preamble. This last bucket includes candidates whose
timing falls outside the window, including echoes. A time-only association
can also belong to a different overlapping transmission. Treat these as
diagnostic categories rather than proof of the underlying failure mechanism.

### Diagnostic results

MATLAB R2025b Update 7, seeds 421, 422 and 423, 150 aircraft, 6 seconds
plus a 1-second tail per run, 2.4 MS/s `cu8`. The scenario flags match the
weak and multipath rows above. The diagnostic adapter's Beast output was
byte-for-byte identical to the stock receiver's in all six runs.

| Scenario | DF17 truth | Matched | No on-time preamble | CRC rejected | Unsupported parsed format |
|---|---:|---:|---:|---:|---:|
| Weak | 10,122 | 709 | 8,677 | 589 | 147 |
| Multipath | 10,425 | 4,855 | 3,419 | 1,994 | 157 |

No truth message was assigned a different CRC-passing payload. The weak
scenarios put 92.2% of misses in the preamble/timing bucket. This still
accounts for 361 of 421 misses among weak-scenario frames at 15 dB or higher.
In multipath, 38.6% of misses had an on-time candidate rejected by the parser.
The [follow-up experiments](RECEIVER_ANALYSIS.md#held-out-results) tested
alternate sampling phases, sequence detection and address-checked repair.
On weak seeds 424 and 425, the full profile recovered 964 of 6,721 replies
versus 719 for the original study receiver. On multipath runs it recovered
3,952 of 6,839 versus 3,510, with 37 unmatched outputs including 36 late
copies. These tests ran our MATLAB-language receiver under GNU Octave 9.4.
The stock MathWorks results above used MATLAB R2025b.

## Optional RF experiments

The experimental MATLAB collision study fits a strong, CRC-verified DF17 waveform in original complex IQ and searches the residual for overlaps. The local pilot tested 54 collisions per condition. Across direct, two-ray, RF-compression and ADC-clipping conditions it added 41 matches to synthetic truth (30, 3, 8 and 0 respectively). None of the four comparisons added unmatched outputs over its baseline. The same trial added no readsb-matched frames on the two short real-capture clips. Keep cancellation opt-in while validating on more independent recordings.

Run [the overlap sweep](runCollisionSweep.m) with Optimization Toolbox.
Each grid contains 54 pairs, or 108 transmitted replies. The direct model
uses one path. The other models test propagation and hardware effects separately.

```matlab
addpath('bench/matlab');
out = tempname;
summary = runCollisionSweep(out, 0, "direct");
disp(summary.cancellation)
```

Use `runCollisionSweep(tempname, 0)` for all four models. Two-ray propagation
uses Phased Array System Toolbox, compression uses RF Toolbox, RF Blockset
and Simulink, and clipping uses Fixed-Point Designer. Positive worker counts
use Parallel Computing Toolbox. The separate [template benchmark](benchmarkCollisionTemplate.m)
requires MATLAB Coder and a configured MEX compiler.

For a 2.4 MS/s recording, pass a fresh [collisionStudyReceiver()](collisionStudyReceiver.m)
to [decodeSigmf](decodeSigmf.m). The receiver fits a waveform only for a
hard-decision CRC pass and preserves the original receiver's packets.
The runner calls `DecodeFinal` on the last block to flush pending overlaps.
Set `Cancel=false` for the baseline. Guarded DC removal is disabled by
default and uses DSP System Toolbox when a finite `DCThreshold` is set.

For calibrated multi-channel experiments, the professor highlighted **Phased Array System Toolbox** for steering, array and channel models. Angle-of-arrival tests need phase-coherent IQ and known array geometry. The offline magnitude-combining comparison above is the baseline. See the [RF toolbox shortlist](../../PROFESSOR_FEEDBACK.md#matlab-rf-tools-from-the-screenshot).

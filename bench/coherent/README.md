# Offline two-channel coherent ADS-B diversity

Group 09 measures how many distinct DF17 broadcasts a two-channel receiver
recovers by combining samples. We compare the individual decodes, their
union, magnitude combining and phase-steered beams.

| Study | What the counts measure |
|---|---|
| [December 9 batch](DEC09_BATCH.md) | Over 25 paired recordings RX1 decoded 482,471 clean DF17 replies. RX2 contributed another 127,890 to the two-channel union, for 610,361 distinct replies. |
| [December 14 helicopter replay](DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows) | Across two helicopters in IQ seconds 24–288, the C++ decoder found 745 distinct replies on either channel. Combining the samples added 62 across the full pass, bringing the total to 807. |
| [Skyline alignment](SKYLINE.md#camera-fit-and-candidate-checks) | A candidate light followed the projected N4174L track. The camera fit used three other aircraft. The identification remains provisional. |

The helicopter replay combines 20 additions from 19 six-second windows
with 42 from the 69 windows originally skipped. MATLAB reproduced all 62
on the same combined IQ. It also decoded one of the original 20 on RX2
alone. Excluding that reply consistently gives **61 additions**. The
separate RTL-SDR matched six of the 42 geometry-based additions.

Use the [dashboard](../group05/README.md#helicopter-demo-script) to replay
the original 20 recoveries. The [full-pass check](../../DEMO_EVIDENCE.md#how-the-helicopter-counts-were-checked)
counts all 62 using saved results. The synthetic tests below use generated IQ
and require no private recordings.

## Analyze a recording

Use the [recording analysis workflow](RECORDINGS.md) for per-aircraft SNR on
one continuous channel or a synchronized pair, baseline fitting across
recordings, and modeled site paths. It accepts raw IQ or SigMF and discovers
aircraft throughout the recording.

## Reproduce

Use Python 3.11–3.13, NumPy, SciPy and the C++20 tools. The pinned
packages below match [analytics CI](../../.github/workflows/analytics.yml).
The original measurements used NumPy 2.5.5 and a release build with Clang 22.1.7 on the Apple Silicon laptop.
Run from the root:

```bash
run=$(mktemp -d /tmp/adsb-coherent.XXXXXX)
python3 -m venv "$run/venv"
source "$run/venv/bin/activate"
python -m pip install numpy==2.2.4 scipy==1.15.2
cmake -S core -B "$run/core" -DADSB_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build "$run/core" --target adsb-iqsynth adsb-demod adsb-beast-import adsb-decode adsb-carrier -j 4
ADSB_BUILD="$run/core" python -m unittest discover -s bench/coherent -v
python bench/coherent/run.py "$run/core/tools" "$run/results"
```

The output includes `summary.json`, `snr-control.json`, decoder logs and
per-fixture reports. Each fixture aggregates three independently seeded
`adsb-iqsynth` waveform scenes at different directions, then adds
independent complex noise to each channel. The unequal case adds a weaker,
noisier RX2, a delayed RX2 echo, start offset, sample rate error and relative
frequency offset. Different senders overlap when their simulated schedules
coincide. The primary configuration is set before scoring. No SigMF truth
enters the receiver or selects the phase hypotheses. Seed 79 has different
directions and packet schedules from seed 31. The weighted test estimates a
weight from measured bursts in the first half and scores the second half.

## Measurements

Counts below are unique DF17 emissions matched one-to-one by exact payload
and within four 2.4 MS/s samples of the reference start, with no fitted
truth-time offset. Duplicate hypotheses with the same payload within 20
12 MHz ticks are consolidated before scoring. Rows from different seeds
represent separate simulations. A/B is the union of the two decodes.

| Fixture | Truth | RX1 | RX2 | A/B | Magnitude alone | A/B + magnitude | Four beams alone | All methods | All recall | Coherent additions over A/B | Coherent additions over A/B + magnitude |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Equal, 31 | 432 | 123 | 121 | 138 | 172 | 175 | 219 | 222 | 51.4% | 83 | 47 |
| Equal, 79 | 417 | 93 | 90 | 110 | 171 | 175 | 209 | 217 | 52.0% | 101 | 42 |
| Unequal + echo, 113 | 415 | 110 | 4 | 110 | 92 | 116 | 92 | 120 | 28.9% | 8 | 4 |

Across the three traffic seeds, all methods reached 559/1,264 (44.2%)
versus 466/1,264 (36.9%) for A/B + magnitude. The four-beam scan produced
zero unmatched DF17 events in these traffic fixtures and three one-second
independent-noise controls. A one-beam subset matched 142/96/45 and an
opposite-phase two-beam subset matched 177/166/74, compared with
219/209/92 for four beams. The samples are too small to estimate an
operational false-positive rate. Non-DF17 outputs were excluded from all
counts. Weak-bit and Kalman repair were disabled uniformly.

The impaired case shows why the single-channel union remains valuable.
Four equal-weight beams alone recovered 92 versus RX1's 110. A constant
gain weight estimated from 34 observed bursts in the first half gave a
whitened RX2/RX1 amplitude ratio of 0.539. On the held-out 213 emissions,
four weighted beams recovered 64 versus 47 for equal weights. The union
with the baselines increased from 62 to 68. This is a fixed-weight
approximation to maximum-ratio combining and assumes the estimated
amplitude ratio transfers to other senders. The phase search remains the
same for both comparisons.

A separate isolated-reference power measurement, with the correct beam
known, measured +3.00 dB for two equal branches, −0.09 dB for equal
weighting with a 0.4 whitened RX2 amplitude, and +0.64 dB with the matching
gain weight, all relative to RX1. These are control measurements with
independent Gaussian noise. They do not predict SNR gain for every ADS-B
burst. The traffic runs took roughly 0.7 s per roughly 1.5 s capture for the
unweighted pipeline on this laptop, including the decoder calls and
temporary file I/O, excluding synthesis and truth scoring.

## Calibration and AoA

- **Timing.** Correlate magnitude envelopes in spaced windows, rejecting
  weak or ambiguous peaks. Fit RX2 sample index as an affine function of
  RX1, reject poorly spread anchors and inconsistent residuals, and linearly
  interpolate on the common sample span. The impaired fixture fits 6.939
  samples and +0.970 ppm against 7 samples and +0.900 ppm, with a 0.154-sample
  worst anchor residual. Linear interpolation changes peak and noise
  statistics. Split known gaps and retunes before processing. The fit can
  reject a persistent timing jump sampled by the anchors. It cannot certify
  the absence of a brief gap between them.
- **Relative frequency.** Average short-lag slopes of the RX2 × conjugate(RX1)
  cross-product where both channels see energy. This mostly cancels the
  transmitter frequency and allows different constant phases across bursts.
  The impaired fixture estimates 303.6 Hz for an injected 320 Hz, with
  cross-product coherence 0.970. This precision is useful over a short burst.
  A residual frequency error accumulates phase across the clip, so absolute
  AoA requires a separate frequency/phase reference.
- **Complex combining.** For noise powers `na`, `nb`, form
  `(a/sqrt(na) + r*exp(-j*phase)*b/sqrt(nb))/sqrt(1+r^2)`. A four-point scan
  steps by 90° and gives each burst multiple phase hypotheses. Median power
  estimates assume representative idle samples and approximately circular
  noise. Setting `r=1` equally weights the noise-normalized channels.
  A supplied post-whitening amplitude ratio supports the weighted case.
  The noise scale of a beam's Beast signal byte differs from that of the
  original channels. Use per-channel records for hardware signal comparisons.
- **AoA.** Estimate the differential phase per decoded burst using complex
  covariance. Reject sparse, low-coherence or split-inconsistent
  measurements. With measured hardware phase subtracted, enumerate solutions
  of `sin(angle) = (phase + 2*pi*k)/(2*pi*spacing/wavelength)` at 1090 MHz
  (wavelength about 0.275 m). A two-element line measures a projection on
  the baseline. Front/back and elevation ambiguities remain, and spacings
  above half a wavelength can yield multiple projected angles. A consistent
  echo can still bias a measurement. Confidence here describes agreement
  within a burst and is not a calibrated angular error bar.

With synthetic hardware phase and a 0.45-wavelength baseline supplied,
seed 31 yielded one angle for 216 of 222 matched events (median absolute
error 0.43°, p95 1.66°). Seed 79 yielded 216 of 217 (0.53°, p95 2.33°).
These cases omit multipath in the AoA measurement. A unit test separately
checks spatial aliases at 1.2 wavelengths and rejects a phase change within
a burst. Absolute angle-of-arrival accuracy on recorded IQ remains unverified.

## Short real clips

Use equal-time excerpts from both original complex channels, up to five
seconds at 2.4 MS/s by default. Record file hashes, sample format, center
frequency, sample-zero timestamps or offsets, clock references and gaps,
gain settings, receiver identity, and antenna coordinates/orientation.
Confirm whether frequency and phase references are shared. Measure per
capture rather than assuming either Pluto+ channel is worse. If a fit is
ambiguous, supply a timing map from independently matched clean bursts or
split the segment. Start with:

```bash
python core/scripts/coherent_iq.py RX1.sc16 RX2.sc16 /tmp/coherent-real \
  --demod "$run/core/tools/adsb-demod" --format sc16q11 --rate 2400000
```

For angular results add independently measured `--spacing-m`,
`--hardware-phase-rad`, and `--frequency-hz` in the reported RX2-minus-RX1
convention. The phase reference is relative to RX1 sample zero after delay
correction. Verify it with a known direction over the full segment. A useful
configuration first runs a known-direction pilot, then applies its calibrated
phase and gain to a separate evaluation excerpt. Hardware phase drift,
large bandwidth/delay or independent oscillators can require a better
fractional delay filter or local calibration.

Compare additions to actual independent corroboration on a held-out capture.
The same two ADC streams processed by a second decoder offer shared-sample
corroboration. Record clean matches to an independent receiver separately.
CRC validity alone does not establish correctness. The [recorded pass study](TRACK_PASS.md)
details the matching rules and [December 14 results](DEC14.md) distinguish
checks on the same samples from independent RTL-SDR reception.

## Beamforming for the skyline demo

The [December 14 study](DEC14.md#steering-and-checks) used a
[December 9 estimate of antenna geometry](RECORDINGS.md#which-lab-antenna-was-rx1)
and recent single-channel fixes to predict the relative phase each second.
Recovered messages never fed back into that prediction. Flipping the phase
by 180° recovered 27 replies under the same strict rule, versus 42 with
the predicted phase. Magnitude combining also recovered nine of those 42.
The gains therefore include diversity from using two channels.

For a new pass, keep the [RF measurements](TRACK_PASS.md#per-reply-rf-evidence)
separate from the [camera clock and pose fit](SKYLINE.md#clock-comparison).
The image can support a track association. It cannot verify the payload of a
particular burst or establish a reflected RF path.

## Provenance

**Existing work reused.** Ryan Santosh's `core/tools/adsb_iqsynth.cpp` and
`core/tools/adsb_demod.cpp` provide generation and decoding, with later RF
improvements by Philip Westling. The study reuses Ryan's `core/scripts/iq-score.py`
with Philip's later timing diagnostics, and Philip's timestamp parser in
`core/scripts/beast_frames.py`. Philip's `core/scripts/iq-diversity.py` from
[PR #54](https://github.com/ryan-air/IE421-G19-ADSB/pull/54) supplies the
magnitude baseline, invoked via its CLI. This experiment is based on
[upstream 6fc4f5e](https://github.com/ryan-air/IE421-G19-ADSB/commit/6fc4f5e).
See [the repository license](../../LICENSE) and [NOTICE](../../NOTICE).
[NumPy 2.5.5](https://pypi.org/project/numpy/2.5.5/) is used through its
BSD-3-Clause-licensed package. No external implementation was copied or
adapted. Array phase and spatial aliases were checked against
[Analog Devices, linear arrays](https://www.analog.com/en/resources/analog-dialogue/articles/phased-array-antenna-patterns-part1.html)
and [grating lobes](https://www.analog.com/en/resources/analog-dialogue/articles/phased-array-antenna-patterns-part2.html).
The weighting model follows receive diversity in
[Tse and Viswanath, *Fundamentals of Wireless Communication*](https://web.stanford.edu/~dntse/papers/main.pdf#page=87)
and [Goldsmith, *Wireless Communications*, §7.2](https://web.stanford.edu/class/ee359/doc/WirelessComm_Chp1-16_March32020.pdf#page=236).

**New contribution.** Aniket Shandilya implemented the offline calibration,
phase bank, angular projection, and controlled comparisons with AI-assisted
development. This work does not draw on Manavi's implementation and makes
no claim of novelty across course groups.

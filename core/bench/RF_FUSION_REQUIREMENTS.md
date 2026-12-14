# Requirements for recovering weak ADS-B signals and estimating aircraft position

The first deliverable is an offline comparison of the current position predictor
and a Kalman filter inside the receiver's repair decision. The wider objective is
to recover more real transmissions from compatible, previously unseen 1090 MHz
captures and report usable position estimates with their uncertainty. The receiver
should distinguish an observed position, a repaired position report, and a
position forecast.

The fixed constant-velocity filter, outage and innovation studies, and opt-in
DF17 repair veto are implemented. The [Kalman handoff](POSITION_PRIOR.md)
records the source files, development evidence, and validation still needed
for a production cutoff.

## 1. Inputs and assets

| Input | Available now | Needed for evaluation or expansion |
| --- | --- | --- |
| Single receiver complex IQ | November 30 Rx2 full capture, 807.95 s of SC16Q11 at 2.4 MS/s. Raw IQ and SigMF ingest already work. | Reserve a new complete session for evaluation. Include weak traffic, busy traffic, quieter periods, and receiver gain settings. |
| Paired raw IQ | The full December 8 archive has two matched-length 19 min 31 s channels at 2.4 MS/s SC16Q11. December 9 skyline has both raw channels for 104.17 s. | Extend paired coverage across sessions and conditions. Reserve a complete session for final evaluation. |
| Frame and track references | Decoded Beast and recording files, per-channel and fused skyline results, historical readsb/MATLAB comparisons, and CPR/velocity decoding. | Build an event index of clean, time-aligned frame copies. Record which receiver supplied each reference. Treat fused output from the same channels as corroboration from shared samples. |
| Simulator and truth | Synthetic positions, exact transmitted bytes and arrival times, plus configurable noise, offsets, collisions, loss and multipath. | Freeze different simulator seeds for development and evaluation. Add mixed maneuver and outage scenarios. Include noise-only and unknown-aircraft cases. |
| Radio and installation metadata | Sample format and nominal rate have been established for the principal captures. Prior receiver offset measurements are available for specific setups. | Confirm antenna coordinates and heights, gains, receiver and clock IDs, center frequency and front-end settings for each session. Record geometry and calibration evidence before interpreting phase or timing as position. |
| Independent position references | Clean later ADS-B fixes and the other receiver's matching frames can serve as observational references. Camera alignment for the skyline pilot is provisional. | For claims of independent physical location accuracy, obtain aligned and independently sourced position references of known uncertainty. Video can supply angular evidence after calibration and clock alignment. |

Minimum manifest per channel: file and checksum, capture/session and receiver
IDs, timestamp origin and time scale, start sample/offset and gaps, actual or
nominal rate with uncertainty, center frequency, sample format and byte order,
I/Q scaling, front-end settings, receiver/antenna location where relevant, and
available calibration files. Record unknown fields explicitly. A 2.4 MS/s
SC16Q11 capture consumes about 34.6 GB per channel-hour before compression.

## 2. First implementation and comparison

- [ ] **Freeze the baseline.** Pin the merged PR #55 code and decoder settings.
  Keep the current position prior as a comparator and use the same retained
  bench scenarios and raw streams for both predictors. Save run config, input
  hashes, and version with each result.
- [x] **Maintain a clean history per aircraft.** Initialize on a clean, plausible
  airborne even/odd CPR pair, keep updates in receiver sample time, and expire
  stale forecasts. A repaired candidate never updates the Kalman history.
- [x] **Build a causal Kalman predictor.** Start with east and north position
  and velocity in local meters. Use actual elapsed sample time for state
  transition and process uncertainty. Compare clean position-only updates
  with clean TC19 ground speed and track updates. Handle missing, stale, and
  outlier observations and ensure repeated candidate queries are read-only.
  Add altitude or a turn model if measured errors justify the extra state.
- [ ] **Calibrate uncertainty.** Estimate position and velocity measurement
  errors and maneuver process noise on development data. Account for
  quantization, repeated CPR references, timing uncertainty, and source
  quality. Check prediction-region coverage by lead time and maneuver before
  treating those regions as probabilities.
- [ ] **Retain RF evidence and a reject outcome.** Preserve sample time,
  preamble/phase scores, bit log likelihoods, original hard bits, CRC
  syndrome, corrected bits, competing hypotheses, and candidate provenance
  in bounded diagnostic output. Calibrate bit scores on truth labels,
  including interference and clipping. Decode the CPR of each full
  candidate before scoring its position residual.
- [x] **Connect prediction to experimental recovery.** Use a second-pass comparison
  on bounded CRC-valid DF17 repairs. Require support from both RF and the
  track, compare against the existing candidate, and allow rejection when
  evidence is weak or ambiguous. Keep clean frames and recovered frames
  separately marked. Predicted location by itself cannot establish an
  address or imply that a particular transmission occurred.
- [ ] **Measure results on separate sessions.** Freeze thresholds before
  opening the held-out runs. Score exact payload and time matches to simulator
  truth and show independent receiver corroboration separately for real IQ.
  Count additional correct frames, previous true frames lost, wrong repairs,
  false DF17 per receiver-hour, and newly confirmed aircraft. Also measure
  forecast error and coverage, hypothesis rejection, CPU cost, memory and
  latency. Treat unmatched real IQ additions as candidates.

The [replay results](POSITION_PRIOR.md) include a synthetic threshold sweep,
controlled IQ degradation, and paired December 8 and December 9 raw IQ tests.
The paired replay now streams the full December 8 archive and exports
candidate labels. The wider Kalman-checked search is the candidate for eventual
default promotion. Track ordinary-frame losses, confirmed recovery gains,
unverified additions, and conflicting labels across independent sessions.

## 3. Requirements for additional RF capabilities

| Capability | Required data and calibration | What to demonstrate |
| --- | --- | --- |
| Weak preamble detection and timing | Continuous IQ including empty or noisy intervals, known preamble and format, real gain and clipping variation, and reference arrival times. | Attribute misses by stage in the C++ decoder. Compare additional valid frames at comparable false detections and compute cost. |
| Successive interference cancellation (SIC) | Unclipped complex IQ, clean strong frames to reconstruct, fractional start, amplitude, carrier phase/frequency, and channel/echo model or a residual check. Simulated mixtures with known overlap and power ratios. | Correct weaker frames recovered across delay, power, and channel conditions. Measure error propagation, duplicates, and baseline losses. |
| Two-channel diversity and soft-bit combining | A common payload and timing association, sample alignment and drift checks, comparable scaling and per-channel noise estimates. Magnitude or soft-bit combining can be evaluated without coherent phase. | Compare the gain over the deduplicated individual receiver union. Use deliberately misaligned and noisy channels as controls. |
| Carrier frequency and Doppler | Original complex IQ, calibrated receiver frequency and drift, receiver location, frequency estimator uncertainty, and transmitter offset/drift estimates from clean history. | Separate propagation Doppler from transmitter and receiver oscillator terms. A single carrier observation supplies weak evidence about radial velocity only after resolving those terms. |
| Coherent beamforming and angle of arrival | Synchronous phase-coherent array channels, surveyed antenna geometry and orientation, and calibration for relative phase, delay, gain and drift, including cable and RF chain effects. | Validate bearing accuracy and ambiguity against known directions and near reflectors. Measure decoder gain separately from angle error. Two synchronized logs do not by themselves establish phase coherence. |
| Time difference of arrival and multilateration | Geographically separated surveyed antennas, calibrated clock offsets and drift with timestamp uncertainty, known front-end delay, reliable direct-path picks, and same-emission association. | Validate geometry and timing residuals. A receiver pair gives one range-difference constraint. A useful unconstrained 3D fix needs additional independent baselines and suitable geometry. |
| RF fingerprint or aircraft type classification | Repeated labeled captures across aircraft, flights, receivers and gain settings, with trusted aircraft IDs/types. Compensate for Doppler, receiver drift and channel changes. | Split by aircraft/flight and receiver as appropriate. Measure errors on unseen transmitters and hardware, include an unknown class, and check that features are not just identifying the receiver or session. |
| Camera or external track fusion | Camera intrinsics/extrinsics and timing alignment, line-of-sight evidence with uncertainty, association labels, or independently timed external position observations. | Establish registration and association accuracy before using the observations to validate or update an RF track. |

## 4. Fusion and evaluation rules shared across capabilities

- Separate signal detection, frame recovery, aircraft association, and
  position estimation in both the outputs and the metrics. Report event
  time, prediction horizon, identity status, uncertainty and provenance.
- Track per-source uncertainty and shared evidence. Multiple decoding
  algorithms operating on one waveform, or multiple fused products built
  from the same input, do not constitute independent sensor confirmations.
  Keep an explicit unknown or ambiguous outcome when competing identities
  or conflicting fixes fit the data.
- Partition by entire capture session before tuning. Include a different
  receiver or site when claiming that the result transfers across hardware.
  Cover weak and strong frames, abrupt turns, outages, crossing tracks,
  altitude changes, quiet RF, dense traffic, near/far collisions, clipping,
  intermittent channels, and clock resets. Withhold data chronologically
  when testing forecasts and keep future positions out of online decisions.
- Keep per-aircraft state and candidate search bounded. Measure real-time
  throughput, p95/p99 latency, skipped blocks, and memory against the
  current receiver configuration. Log when measurements are missing,
  filtered, or too uncertain to use. Preserve the ability to replay the
  same capture with each experimental stage disabled for comparison.

## Most useful additions from the supervisor

1. A new raw paired capture that can stay untouched until the settings are
   frozen, ideally with a different time, gain or receiver setup and some
   quiet, busy, and weak-signal intervals.
2. A recording manifest with receiver locations, gains, clock/LO reference,
   actual or nominal sample rate, channel mapping, dropped samples, and
   calibration procedures or traces. For the first prototype, sample
   format, rate and a reliable sample timeline are enough.
3. Concurrent independent frame references and, for physical location
   validation, independent position observations with timestamps and
   uncertainty. For AoA or multilateration only, include the relevant
   array or remote station geometry and synchronization evidence.

## Project and research references

- [PR #55](https://github.com/ryan-air/IE421-G19-ADSB/pull/55),
  [receiver documentation](../README.md), and
  [capture and benchmarking notes](../../REPRODUCING.md).
- [Ren, Wang and Zhang (2019), ADS-B correction using matched-filter bit confidence](https://doi.org/10.1016/j.phycom.2019.100788).
- [Yang, Sun and Rajan (2022), ADS-B prediction and maneuver results](https://repository.tudelft.nl/record/uuid%3A00547734-93e1-4eca-af9d-3d126fa5bb22).
- [Olive et al., measurement noise and trajectory filtering](https://journals.open.tudelft.nl/joas/article/view/7882).
- [OpenSky receiver timing and TDoA position verification study](https://journals.open.tudelft.nl/joas/article/view/7205).
- [Schmidt (1986), emitter direction estimation from array measurements](https://doi.org/10.1109/TAP.1986.1143830).

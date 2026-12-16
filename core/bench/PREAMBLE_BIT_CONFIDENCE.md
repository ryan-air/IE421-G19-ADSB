# C++ preamble, timing, and bit-confidence study

See [round 2 research and the C++ replay probe](PREAMBLE_BIT_CONFIDENCE_ROUND2.md)
for the phase and gate trade-offs, and a proposed soft-output extension of
the existing sequence detector.

The first experiment measures where a truth-labeled DF17 transmission drops
out of the C++ decoder. The first receiver experiment tests one extra timing
phase after the stock decoder exhausts its search at the selected start.
Keep the Kalman settings, CRC rules, search pools, and track inputs frozen
while evaluating both. Candidate generation, RF ranking, and position-gate
calibration are separate experimental variables.

## Starting evidence

- The MATLAB comparison attributed 859 of 1,321 readsb-reference misses to
  peak selection or preamble validation. Its relaxed chip check recovered
  more reference frames and produced more uncorroborated outputs. The C++
  decoder recovered 97.05% of the readsb reference on that same window
  with weak-bit flips disabled. Measure the C++ stage distribution directly.
  See the [MATLAB diagnostics](../../bench/matlab/README.md).
- The latest paired C++ batch yielded 51 exact companion copies out of
  235 fallback additions. The 184 unresolved outputs describe the
  limitation of the reference, including after the companion IQ audit.
  The controlled mixed-overlap replay recovered 598 exact fallback
  payloads versus 580 for legacy, with zero wrong outputs at the tested
  starts. It establishes behavior under the injected conditions.
  See the [Kalman handoff](POSITION_PRIOR.md).
- The C++ scan uses a fast four-pulse window gate, followed by per-phase
  signal and pulse-to-quiet checks. It tries five fractional phases per
  sample by default. The half-chip reader can test several phases, and the
  sequence detector runs on the strongest failed phase. The full-frame
  timing fit runs after acceptance. The receiver also has post-decode
  first-arrival retiming and duplicate suppression. Preserve these paths
  in the initial experiment. See the [demodulator](../src/demod/demod.cpp).

At 2.4 MS/s, a sample spans about 0.417 µs and a PPM half-chip is 0.5 µs.
Sample integration and a shared sample near a chip boundary can affect
both half-chip measurements. The existing sequence detector models
fractional sample overlap and the preceding bit. Reuse that geometry
when testing the second phase.

## Experiment 1. Attribute misses before changing behavior

Build a diagnostic cohort with three sources. Store the exact input
checksum, receiver, parent session, sample range, binary, preset, and RNG
seed in the run manifest.

| Source | Use |
| --- | --- |
| Known synthetic bursts | Exact payload and arrival truth. Sweep fractional sample phase, attenuation, noise, overlap, echo delay, and sample clipping separately before mixing impairments. Preserve the seed and transmitted geometry. |
| Controlled real IQ | Start from exact paired clean bursts. Preserve preceding track history and modify only selected target windows. Include attenuation, erased targets, preamble overlap, payload overlap, and late-tail overlap. Vary donor delay, amplitude, and carrier relationship and retain the donor truth. |
| Natural paired captures | Start from the complete set of clean companion airborne DF17 events, then score the tested receiver at the aligned times even when it emitted nothing. Preserve unmatched and ambiguous cases. Use these data for exact recovery and corroboration coverage. |

Use continuous samples for the primary replay. A manifest window may begin
with cold state, so record the time since reset and report a warmup-stratified
result. If a diagnostic window is re-read, restore the noise and track
context or report it as a forced diagnostic instead of a normal decode.
Use December 8 and December 9 as development data. The early and late clips
from the same December 9 recording belong to one session. Allocate separate
unseen sessions to calibration and final measurement.

Trace a bounded set of sample ranges while running the stock scanner.
The trace must observe skipped positions as well as attempted phases.
Use absolute integer sample coordinates and fractional phase, and retain
the output's raw and retimed timestamps. Keep comparator logic and its
known payloads outside the decoder.

| Stage | Minimum diagnostic fields |
| --- | --- |
| Scanner | Expected event neighborhood, whether samples were visited or skipped, previous accepted frame and resume point, buffer or EOF boundary, four gate window scores and noise estimate. |
| Preamble | Per-phase four pulse values, quiet mean and variance, minimum pulse ratio, score gap to the next phase or local start, rejection reason. |
| Payload | Hard bytes, format, syndrome, sequence-detector phase and result, RF-only bit margin and signed log odds, and clipping or pulse-residual flags for sampled targets. |
| Repair | Ordered weak positions, flip budget, actual enumerated candidates, same-address and track eligibility, RF and innovation vetoes, later-preamble suppression, result, and explicit no-output reasons. |
| Emission | Payload, raw and retimed start, correction type, duplicate and skip decisions, and whether clean track inputs changed. |

As a first regression test, compare outputs, timestamps, and track updates
with tracing enabled and disabled over identical input and arbitrary chunk
splits. The current extended-candidate observer sees only candidates with
a computed innovation. Use a read-only diagnostic path for the stage trace.

Match references one-to-one after scoring. Use the established four-sample
window for the primary field comparison. Record timing residuals and
separately examine wider windows for echoes and timestamp shifts. Exact
bytes decide the outcome. A different payload nearby may belong to a
different transmission. A clean companion decode establishes the
transmission's time and bytes, with visibility in the tested channel still
unknown in some cases.

For a known target with a plausible matching phase, XOR its hard bytes
with the reference to find the required bit changes. Report both:

1. **Pool recall** at 8, 16, and 24 positions. Count the share of eligible
   hard reads whose required bit changes all lie in the pool and within
   the format's existing one- or two-flip budget.
2. **Exact candidate recall** after enumeration and before spatial veto.
   Record the loss from format, address, eligibility, RF cost, and ranking
   separately. Also report exact emitted payloads over all truth events,
   including those with no accepted preamble or eligible hard read.

For a repairable error pattern, the largest weak-pool rank of its required
flips is the smallest pool size that could contain the full correction.
Keep patterns with too many errors, forbidden bit positions, or unreliable
timing in separate outcome counts. A reference-constrained phase search is
useful as a diagnostic ceiling. Production candidates must be selected
using local RF evidence alone.

## Experiment 2. One bounded timing retry

Use the runner-up phase from the C++ preamble scan as the first prototype.
Keep the current integer start, sample-overlap tables, and minimum signal
and quiet-pulse checks. Among phases that pass these checks at that start,
select the second-best preamble score using the existing score and an
explicit stable tie rule. Try at most one extra sequence-detector pass,
after the stock hard, sequence, and repair paths have failed.

The retry should accept only a complete CRC-clean DF17 at first. It must
honor the existing later-preamble guard and the short CRC-only scan under
a repaired burst's tail. When a stronger later start is known to be a
normal candidate, defer to the main scan. Keep the normal timing fit,
deduplication, and echo handling. Verify edge behavior at the scan and
buffer boundaries and under arbitrary input chunking. In the field A/B
run, count previously correct outputs lost if an earlier retry changes
the scanner resume point.

First replay the existing fractional grid with the extra phase. If
reference-constrained analysis shows clean decodes concentrated between
grid points or on the adjacent sample, test a finer local fit or adjacent
start on a new development run. Count each extra sequence pass and report
work per million input samples. An additional broad scan or relaxed
preamble check needs its own comparison against erased starts and real
background IQ before use on continuous input.

Suggested implementation order:

| Increment | Behavior and verification |
| --- | --- |
| 1 | Add bounded observational traces to the existing C++ replay. Check byte- and timestamp-identical output and warmup handling. Produce the stage and pool-recall tables. |
| 2 | In a diagnostic replay, add the CRC-clean runner-up-phase experiment. Compare exact and wrong outputs, baseline losses, duplicates, and work by RF condition. Keep truth-guided phase selection as a separate diagnostic. |
| 3 | Only after a benefit is measured, add an opt-in continuous-stream prototype. Replay the same IQ cold and warm, vary chunk boundaries, and measure CPU without trace logging. |

## Experiment 3. Bit confidence at a fixed repair budget

Within a single phase, the current RF-only log odds is proportional to
`pulse_level * (first - second) / chip_variance`. The scale is shared by
bits in that phase. A positive rescaling preserves their margin order
before clamping, with possible changes to ties, absolute RF-cost checks,
and cross-phase ranking. Fit probability calibration separately from
changes intended to improve weak-pool recall.

Start with a small bit-local model. Use the existing signed contrast for
the direction and estimate confidence from both half-chip values relative
to the local baseline and expected pulse level. Penalize anomalous
both-halves energy, nearly missing pulses, clipping, or disagreement
between plausible phase hypotheses. As a first ablation, compare the
stock absolute score, calibrated stock score, and local reliability
score at the same 8/16/24 pools and flip budget. Avoid widening the search
while comparing scores. Preserve the RF-only score separately from any
decoded-field prior and evaluate airborne positions with no new position
bit prior.

An interpretable prototype can apply an attenuation factor to the signed
stock log odds using a small table of pulse-fit residual and phase
agreement bins. Fit on known bits from controlled sources and separately
check field reliability where the companion provides exact labels.
Validate the probability scale with reliability bins, Brier score, and
log loss, keeping packet/session clustering visible. Validate ranking
with actual error-bit ranks and pool recall. Validate receiver behavior
with full-payload outcomes and the frozen RF cost limit. A rescaled
probability can shift that limit's effective behavior, so isolate ranking
and acceptance in the comparison.

If timing dominates, estimate bit reliability across a bounded set of
plausible phases using their preamble evidence. These phases share samples.
Use a mixture of hypotheses, such as a weighted average of per-phase bit
probabilities with normalized weights, when testing marginalization.
Treat it as an empirical model because the weights share RF input with the
payload decisions. Consider a sequence-based soft-output detector only
after measuring whether this smaller change helps. Treat strong-overlap
cancellation as a separate IQ residual experiment.

## Evaluation and decision

- Measure exact added payloads per known target and per channel-hour,
  confirmed wrong output at known target or erased starts, correct
  baseline frames lost, duplicates and late copies, false preamble
  triggers, and nanoseconds per complex sample. Report counts by session
  and impairment stratum. Measure production-path cost without tracing.
- Select parameters on calibration sessions using a prespecified
  false-output and CPU budget. Compare the production path, timing retry,
  bit score, and combined variant on identical input. Freeze settings
  before the final held-out run.
- Require paired recovery gains and preservation of correct reference
  frames. Quantify the confidence limit for the incremental wrong-output
  rate and carry unresolved natural labels as a separate count. Use
  controlled replay for known impairments and independent receive paths
  for the natural field claim. The opt-in Kalman candidate has a separate
  default-promotion criterion in the [maintainer handoff](POSITION_PRIOR.md).

## Research references

- Harman, Gertz and Kaminsky studied preamble qualification and bit
  confidence using received amplitude patterns in the presence of
  overlapping ATCRBS pulses. Their experiments motivate distinguishing
  agreement with the expected pulse amplitude from the larger-half
  decision. Their receiver's numerical thresholds do not transfer
  directly to this SDR. [MIT Lincoln Laboratory, 1998](https://www.ll.mit.edu/r-d/publications/techniques-improved-reception-1090-mhz-ads-b-signals)
- Ren, Wang and Zhang studied matched-filter decoding and confidence-ranked
  error correction in low-SNR satellite ADS-B, with simulation evaluation.
  Their study motivates tracking where real errors rank in the bounded
  search. [Physical Communication, 2019](https://doi.org/10.1016/j.phycom.2019.100788)
- Leonardi, Strohmeier and Lenders model different 1090 MHz interference
  types with different overlap windows. Mix separate interferer types and
  packet regions when measuring garbling sensitivity. [OpenSky workshop, 2019](https://lenders.ch/publications/conferences/opensky19_1.pdf)

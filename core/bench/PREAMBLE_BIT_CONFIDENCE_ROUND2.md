# Preamble and bit-confidence research, round 2

Keep the production phase grid and fast gate while instrumenting the C++
receiver. The new replay shows why a timing experiment should be additive.
A denser grid recovered some companion-confirmed packets and also lost
some that the stock grid found. The existing sequence detector contributed
substantially more verified recoveries than the broad threshold changes
in this probe. That makes a bounded alternate phase and a soft-output
version of the existing detector the useful next comparisons.

## C++ replay probe

I extracted the first 30 seconds from both receivers in the first two
December 9 early-pair windows, with capture-clock starts 08:22:14.997 and
08:23:59.164. These are four channel clips and one parent session.
The comparison skips the first 12 seconds of each clip and scores 72
channel-seconds. It uses 3,643 clean companion airborne DF17 references,
with the existing sample-clock alignment and the established four-sample
match tolerance. Matches require one-to-one equality of the complete
payload. Weak-bit repair was disabled in every arm. Stock settings used
five phases and enabled the sequence detector. Every other arm changes
one setting. IQ was read from the early-pair archive identified by
SHA-256 `e045dd162033a11c29f3e12e7e25d6f0575ce6cf4097f19c81eba0398870f5b0`,
using decoder SHA-256
`7293ebe6623288890b9e805ebb05151c3ad5391c6eff55a9f2079799d79d4e8b`.

| C++ setting | Exact companion matches | Stock misses recovered | Stock matches lost | Outputs without companion match | Stock local outputs lost |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stock | 1,908 | 0 | 0 | 1,735 | 0 |
| Fast gate 0.75 | 1,908 | 0 | 0 | 1,735 | 0 |
| Pulse-to-quiet ratio 1.05 | 1,913 | 5 | 0 | 1,754 | 0 |
| Eight phases | 1,925 | 33 | 16 | 1,776 | 60 |
| Ten phases | 1,927 | 40 | 21 | 1,805 | 63 |
| Twelve phases | 1,934 | 42 | 16 | 1,797 | 57 |
| Sequence detector disabled | 1,823 | 0 | 85 | 1,562 | 258 |

The fast-gate change increased positions sent through the phase checks
from 44.6 million to 72.0 million. The pulse-to-quiet change increased
positions qualifying as preambles from 2.01 million to 4.62 million.
These work counters cover the full 30-second clips and include repeated
positions around the same bursts. The reference counts cover only the
scored interval. The additional outputs lacking companion matches have
unknown correctness. Even when the match window was widened to ±1 ms,
none of the stock companion matches lost by the eight-, ten-, or twelve-phase
arms appeared at a nearby timestamp with the same bytes.

At a fixed integer start, the code evaluates phase offsets `p/N` in
sample units. The 8- and 12-phase grids replace most of the five stock
phase offsets. They also affect preamble acceptance, sequence-phase
selection, which early frames take priority, and the resume point after
an emission. The probe therefore measures a whole-decoder configuration
change. The ten-phase grid includes all five stock offsets and still lost
21 verified stock outputs. A timestamp check found no preceding emitted
Mode S frame whose nominal resume interval accounted for those losses or
the eight- and twelve-phase losses. The stage trace must locate the cause
before attributing the losses to a change in scanner dead time.

### Separate-session cross-decoder check

I repeated the original six arms on November 30 RX2 IQ, starting
240 seconds into the file, with the same 12-second warmup and 18-second
score interval. The reference was the earlier readsb decode of this same
IQ with bit correction disabled. The full recording provided 39,197
clock anchors with a p99 residual of two Beast ticks.

| C++ setting | Exact matches out of 457 readsb references | Readsb matches gained vs. stock | Readsb matches lost vs. stock | Outputs without readsb match |
| --- | ---: | ---: | ---: | ---: |
| Stock or fast gate 0.75 | 446 | 0 | 0 | 65 |
| Pulse-to-quiet ratio 1.05 | 446 | 0 | 0 | 67 |
| Eight phases | 450 | 7 | 3 | 75 |
| Twelve phases | 454 | 8 | 0 | 72 |
| Sequence detector disabled | 430 | 0 | 16 | 26 |

The cross-decoder check repeats the lack of a gain from lowering the fast
gate and the usefulness of the sequence detector. Readsb shares the IQ,
so this comparison supplies independent software evidence and can miss
receptions both decoders fail to recover. Even with no lost readsb matches
at twelve phases, 15 stock C++ outputs lost exact payload-and-time matches
in that arm. Their correctness requires additional evidence.

### Reproducing the probe

Read the first 72,000,000 complex samples of each early-pair member.
For November 30, seek to sample 576,000,000 and read 72,000,000 samples.
Use SC16Q11 at 2.4 MS/s. Run the same command for each variant with just
one of `--gate 0.75`, `--pulse-quiet 1.05`, `--phases 8`,
`--phases 10`, `--phases 12`, or `--no-sequence` appended:

```sh
core/build/release/tools/adsb-demod CLIP.sc16 --format sc16q11 --rate 2400000 \
  --weak-bits 0 --beast CLIP-stock.beast
```

For the paired clips, align with the corresponding companion clean Beast
run. For November 30, use `rx2-verified-full/readsb.beast` from the earlier
comparison under `core/build/real-iq-validation`. The November 30 fitting
offset is −6,002,401 Beast ticks from reference time to local time, before
subtracting the clip's origin. For both cohorts, score read times in
`[12 s, 30 s)` relative to the clipped input. The replay summaries and
timing diagnostics are under `core/build/preamble-round2-scout`. Wall
times from the concurrent scout are exploratory. Use a warmed sequential
run to determine CPU cost.

## Where the literature changes our design

- **Separate preamble qualification from confidence.** Harman, Gertz
  and Kaminsky used expected pulse amplitude to qualify bit choices in
  the presence of overlapping replies. For preamble qualification they
  also evaluated energy in the first data bits. Test early data pulse
  support as secondary evidence on marginal preambles. Hard-requiring
  every early pulse would preferentially discard some of the corrupted
  frames this project wants to recover. Their higher-resolution samples
  and interference regime call for a new calibration on our SDR.
  [MIT Lincoln Laboratory, 1998](https://archive.ll.mit.edu/mission/aviation/publications/publication-files/ms-papers/Harman_1998_DASC_MS-13181_WW-18698.pdf)
- **Make interference part of the fixture.** Chiocchio and colleagues
  analyzed pulse consistency, multipoint confidence, and Mode A/C overlap
  in simulations with linear and logarithmic receiver models. Their
  detailed conference implementation targets 24 MHz. Use the concepts
  of pulse consistency and multiple interferer types at our sample rate
  and front-end scaling. Kinds of overlap, and whether the preamble or
  the payload is hit, need distinct strata.
  [Conference paper](https://www.ursi.org/proceedings/procGA17/papers/Paper_C25-1%281552%29.pdf) ·
  [2020 journal study](https://doi.org/10.1016/j.phycom.2020.101171)
- **Treat decoders as engineering references.** FlightAware's 2.4 MHz
  implementation tries fractional reads after preamble qualification and
  scores the resulting messages. The readsb development source compares
  phase-specific preamble magnitudes against a quiet-sample reference
  and screens the format early in each attempted demodulation. The
  useful patterns are a cheap proposal stage and a bounded set of
  payload reads. Their source alone cannot establish comparative
  accuracy against this receiver.
  [FlightAware dump1090](https://github.com/flightaware/dump1090/blob/master/demod_2400.c) ·
  [readsb development source](https://github.com/wiedehopf/readsb/blob/dev/demod_2400.c)
- **Rank errors, then calibrate.** Ren, Wang and Zhang evaluated
  confidence-driven correction in a low-SNR simulation. Their result
  supports measuring whether actual error bits rank within the search
  budget. Report the reliability of probability estimates separately
  from changes in the ranking of those bits.
  [Ren et al., 2019](https://doi.org/10.1016/j.phycom.2019.100788)

## A diagnostic preamble score for borderline starts

For the offline diagnostic, fit an amplitude and intercept to the four
pulses using the same fractional sample-overlap geometry as the sequence
detector. Compare the fit against an intercept-only model on the same
sample support for each phase. For a fixed template $x$ and received
magnitudes $y$, a positive-amplitude least-squares score is

$$
\Delta(\phi)=\frac{\max(0,\langle x_\phi-\bar{x}_\phi,\,y-\bar y\rangle)^2}
                  {\lVert x_\phi-\bar{x}_\phi\rVert^2}.
$$

This equals the unweighted residual-sum-of-squares improvement when the
intercept is free and fitted amplitude must be nonnegative. It is a
template fit score. The distribution under real background RF should be
measured separately. Magnitudes and samples after the front-end filter
need not have independent Gaussian residuals.

For the limited trace windows, record how much each pulse contributes and
the residual in the quiet intervals. Distinguish weak-but-consistent
pulses from a fit dominated by one large spike. A small check of the
first data symbols can be a later ablation. Estimate the false-preamble
work on continuous background and offset controls, and evaluate known
bursts with injected preamble interference at the same score levels.
Keep the present fast gate and phase acceptance rules for the first
alternate-phase retry. Test the preamble fit first as an offline ranking
feature. If that feature finds cases the fast gate rejected, run a
separate experiment on gated-out candidates.

## Soft bit reliability from the existing C++ trellis

The current half-chip reader forms two weighted integrals from the same
sample stream. For iid sample noise with variance $\sigma^2$, the
half-chip covariance is $\operatorname{Cov}(w_0^T y,w_1^T y)=\sigma^2 w_0^T w_1$.
I evaluated the C++ overlap-weight formula across all five phases and
all 112 payload bits. Half-chip noise correlation ranged from 0.094 to
0.338. The correlation between neighboring signed bit contrasts ranged
from -0.205 to -0.062. These are geometry calculations under an iid
sample-noise assumption, with actual IQ statistics still to be measured.
They show where the independence assumption can fail even before
including interference and front-end filtering.

The stock sequence detector already scores the overlap with each sample
once. It builds four transitions per bit for the preceding and current
bit values, and its hard Viterbi pass keeps survivor words. Cache the
branch costs for a diagnostic call on an existing phase, with per-bit
transition order 00, 01, 10, 11. Keep raw squared-error units for the
first ranking experiment. A backward minimum-cost pass supplies the
cheapest completion after either bit value.

Let $\gamma_i(a,b)$ be the branch cost for predecessor $a$ and
current bit $b$. Define $\alpha_i(a)$ as the prefix cost before
transition $i$ and $\beta_{i+1}(b)$ as the suffix cost after it.
The minimum score consistent with each bit value is

$$
C_i(b)=\min_a\{\alpha_i(a)+\gamma_i(a,b)+\beta_{i+1}(b)\}.
$$

Rank uncertainty by $\lvert C_i(0)-C_i(1)\rvert$ at the fixed phase.
Preserve the sign for comparison with the hard bits. Under a
Gaussian residual model with a common known variance, the log odds
of one is approximated by $(C_i(0)-C_i(1))/(2\sigma^2)$ if the costs
are raw squared errors. This uses the best path under each bit
constraint. A calibrated probability requires validation on labeled
data. For bit posteriors that sum over paths, use log-sum-exp forward
and backward recursions. The [BCJR paper](https://research.ibm.com/publications/optimal-decoding-of-linear-codes-for-minimizing-symbol-error-rate)
provides the general construction.

For a complete candidate, score the actual candidate path. Comparing a
one- or two-bit flip to a fixed base word touches only the changed
transition indices $i$ and $i+1$ within the frame. Use the union of
those indices. For adjacent flips, the shared transition can behave
differently from either flip scored separately. For example, in a
two-bit illustrative trellis with path costs $C(00)=0$, $C(01)=4$,
$C(10)=8$, and $C(11)=4$, the two individual flip costs total 12
and the joint flip costs 4. This also shows why summing marginal
confidence gaps cannot supply a joint candidate likelihood.

An exhaustive numerical check on 200 fixed-seed trellises of one to
eight bits reproduced the constrained costs and the full-path deltas
for every one- and two-flip position pair tested. This verifies the
recursions and indexing for short cost tables. The production detector
implementation and packet recovery remain to be validated.

## Implementation discriminators

1. **Log before changing decisions.** In known-event windows, distinguish
   initial gate rejection, all-phase preamble rejection, format rejection,
   bad hard CRC, failed sequence decode, generated candidate, candidate
   veto, and scanner skip. The existing `min_signal_ratio` is used in
   both the fast-gate threshold and the phase signal test. Varying it
   alone cannot identify which stage drives recovery. Record hypotheses
   per event and preserve byte- and timestamp-identical output when
   tracing is enabled.
2. **Test an additional phase with the stock grid intact.** As an offline
   counterfactual, measure whether one additional sequence decode after
   a stock failure produces full CRC-clean DF17. Try the runner-up
   accepted phase using no reference bytes. Compare against an
   oracle phase chosen only during scoring. Report runner-up successes
   per attempted retry and the share of oracle-recoverable frames the
   retry finds. In the continuous A/B
   prototype, check whether a new accepted frame changes the skip point
   and suppresses a baseline frame. Require the existing later-start
   guard and test crossed-buffer and EOF conditions.
3. **Compare bit-ranking methods on the same hard word.** For the
   ranking-only comparison, hold phase and base word fixed and compare
   half-chip margins, amplitude- or overlap-aware confidence, and
   trellis gaps at the same one/two-flip limits and 8/16/24 positions.
   In a distinct experiment, allow the trellis hard word as the seed
   and measure both the change in bit errors and the change in pool
   recall. Compare local RF candidate path costs separately before
   changing any acceptance threshold. Magnitude-domain squared errors
   and the production RF flip-cost cutoff have different units.
4. **Retain separate success criteria.** At the stage level, score exact
   time/payload matches, oracle recoverability, attempts per million
   samples, and baseline losses. For confidence calibration, evaluate
   reliability diagrams and Brier or log loss on known bits, reporting
   results separately for isolated, preamble-overlapped, payload-overlapped
   and clipped samples. For a receiver comparison, require exact
   incremental recovery at a prespecified wrong-output budget on
   controlled data and fresh field sessions. Treat unresolved field
   outputs as unresolved. Measure CPU with tracing disabled.

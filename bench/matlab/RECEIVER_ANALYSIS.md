# Why the MathWorks ADS-B example misses frames

The biggest measured loss on real IQ is preamble validation. Improving
payload decoding alone cannot recover a frame that never reaches the parser.
On reflected IQ, the payload detector matters too. A controlled comparison
also found that clipping in the synthetic IQ makes a group of high-SNR
messages hard to decode, so those misses should be assessed separately.

## Improved receiver profiles

The MATLAB-language study receiver now offers two ways to improve on the
initial soft-gate receiver. Run either profile through the existing SigMF
adapter to score it on exactly the same samples as the stock example.

```matlab
addpath('bench/matlab');
fast = preambleStudyReceiver('soft', true, 1, 'repair');
full = preambleStudyReceiver('soft', true, 1, 'sequence-and-repair', true, true);
decodeSigmf('BASE.sigmf-meta', 'BASE.fast.beast', fast);
decodeSigmf('BASE.sigmf-meta', 'BASE.full.beast', full);
disp(fast.Statistics());
disp(full.Statistics());
```

Both profiles try timing phases in decreasing order of preamble contrast
and stop at the first valid CRC. That preserves the
original choice of the strongest valid phase. CRC calculation now works one
byte at a time through a lookup table. The plain ranked receiver produced
byte-identical Beast on the original baseline, weak and multipath seed 421
captures. At a contrast threshold of 0.75, its weak case reached the CRC
check 7,094 times, down from 7,818 with the earlier exhaustive loop. Three
alternating runs on weak seed 421 took a median 5.48 CPU seconds for the
ranked receiver and 17.52 CPU seconds for the earlier version, with
byte-identical Beast output. These are Octave measurements on this host.

The fast profile also uses CRC-guided repair. A nonzero syndrome must
uniquely identify one or two of the four lowest-margin bits after the format
and address fields. A repair can be emitted only if a frame with an intact
CRC verified that ICAO address in the previous 60 seconds. Only frames with
an intact CRC add or refresh an address. This recovers some of the one-bit
and two-bit payload errors seen at low SNR.

The full profile tries a two-state sequence detector before applying repair.
It estimates amplitude and noise from the preamble and fits the sequence to
the magnitude samples. Each shared sample contributes once, with its
expected magnitude based on which portions of the two adjacent chips carry
a pulse. The best survivor through the five format bits prunes candidates
that cannot produce DF17 on this path. The detector can try one additional
phase when the hard bits at that phase already indicated DF17. A zero CRC
is required to emit the resulting payload.

The full profile checks for an arrival 9–40 µs before the decoded copy. A
candidate first needs 0.90 correlation with the waveform prefix before the
echo. It then needs 0.85 correlation over the payload samples where the
decoded copy is quiet. The second check distinguishes two nearby replies
with similar preambles. The receiver keeps output in time order and
deduplicates identical payloads within 200 µs.

When it finds no earlier copy, the full profile compares the complete
decoded waveform at the chosen time and the two adjacent 12 MHz ticks.
This refines the event timestamp independently of the timing phase that
produced valid bits. The [capture clock experiments](../../REPRODUCING.md#iq-capture-clock-accuracy)
measure both the remaining decoder error and the larger error from treating
a drifting ADC as a calibrated clock.

On tuning seed 421, the sequence detector and address-checked repair were
tested separately before combining them. The timing retry is run after the
first sequence fit fails. All counts are matches to SigMF truth.

| Configuration at contrast 1.0 | Weak / 3,316 | Multipath / 3,417 | Multipath late copies |
|---|---:|---:|---:|
| Ranked hard decisions | 298 | 1,620 | 14 |
| Hard decisions and repair | 378 | 1,730 | 25 |
| Sequence fit at one phase | 369 | 1,763 | 24 |
| One sequence fit and repair | 410 | 1,808 | 32 |
| Two sequence fits when warranted, with repair | 419 | 1,816 | 34 |
| Full profile with waveform verification | 419 | 1,838 | 12 |

On the two tuning scenarios, increasing the contrast threshold from 0.75
to 1.0 cost at most one match for the single-phase sequence receiver. In
weak seed 421 it reduced sequence fits from 71,292 to 26,793. With both
sequence and repair at 1.25, the sequence-retry variant lost another five
weak matches relative to 1.0. The profiles used 1.0 for the held-out trials.

The prefix-only retiming trial recovered 22 direct-path timestamps in
multipath seed 421. It also assigned early timestamps to 10 valid baseline
frames and 43 valid busy frames. These errors prompted the whole-payload
verification step, which preserved all 22 recoveries on seed 421, and a
separate baseline and multipath control on seed 426.

### Held-out results

The receiver settings were selected on seed 421. For verification, the
baseline, weak and multipath scenarios were regenerated with seeds 424 and
425. The busy control used seed 424 with 600 aircraft. The original study
receiver uses the soft gate, a contrast threshold of 0.75 and hard payload
decisions. The ranked implementation reproduces its output while using the
cheaper phase search and CRC path. GNU Octave 9.4 ran the MATLAB-language
profiles. C++ ran on the same SigMF files with default options.

| Held-out scenario | DF17 truth | Original study | Fast profile | Full profile | C++ |
|---|---:|---:|---:|---:|---:|
| Baseline, seeds 424–425 | 6,839 | 5,436 | — | 5,530 | 5,501 |
| Weak, seeds 424–425 | 6,721 | 719 | 874 | 964 | 896 |
| Multipath, seeds 424–425 | 6,839 | 3,510 | 3,779 | 3,952 | 3,913 |
| Busy, seed 424 | 13,795 | 7,533 | — | 7,873 | 7,773 |

The full profile produced zero unmatched DF17 outputs in baseline, weak and
busy. The stronger echo check avoided all early assignments introduced by
the prefix-only trial on the baseline and busy controls.
It produced 37 unmatched outputs in multipath, including 36 late copies and
one payload absent from truth that the original study receiver also emitted.
C++ produced 20 unmatched, all late copies, on those multipath recordings.
The matched counts measure these simulations and account for timing as well
as payload correctness.

On the independent seed 426 control, the full profile matched 2,825 of
3,505 baseline replies and all outputs matched truth. C++ matched 2,817.
For multipath on that seed, the full profile matched 2,001 versus 1,954 for
C++. The full profile emitted 11 unmatched outputs and C++ emitted 27, all
late copies. The 12-second noise-only control produced zero output frames.

## What the stock receiver logs show

These results come from the existing [MathWorks comparisons](README.md#real-capture-diagnostics).
On the first minute of the November 30 capture, the stock example matched
3,897 of readsb's 5,218 DF17 frames (74.68%). C++ matched 5,126 (98.24%). The
diagnostic receiver reproduced the stock Beast bytes and attributed its
1,321 misses as follows.

| Result near the readsb arrival time | Frames | Share of misses |
|---|---:|---:|
| Selected a peak and failed the preamble chip check | 725 | 54.9% |
| Selected no peak in the timing window | 134 | 10.1% |
| Accepted the preamble, then failed CRC | 439 | 33.2% |
| Accepted the preamble, then read an unsupported format | 23 | 1.7% |

The timing window was four input samples (1.67 µs) after clock alignment.
An overlapping transmission can be associated with the wrong candidate.
Of these misses, 1,064 were in readsb's lowest signal-byte band, and 297 of
the 439 CRC-rejected payloads differed from readsb by one bit. Choosing the
bit to flip at runtime would require receiver-side evidence such as its
decision margin.

The prior stock-example experiments separate two proposed changes. Allowing
one preamble chip to disagree recovered 336 additional readsb matches in
this minute and raised unmatched MATLAB outputs from 313 to 411. Trying a
second, separated correlation peak with the strict chip check recovered
32 more readsb matches. The unmatched outputs on real IQ need independent
validation. On the existing three-seed synthetic traces, 8,677 of 9,413
weak-signal misses had no accepted on-time preamble. In multipath, 2,151 of
5,570 misses reached the parser and failed CRC or format validation.

The busy test has a separate capacity issue. The 600-aircraft input filled
the stock example's 45 candidate slots. Expanding to 180 let the example
finish, with 6,564 matches out of 13,615 truth messages. Current C++ recovered
7,670 on that scenario. Capacity and sensitivity need separate controls.

## Controlled C++ comparisons

Release build at `d4e8d34`. The nine cu8 files reuse seeds 421–423, 150
aircraft, 6 s of traffic plus 1 s of noise, and 2.4 MS/s. Weak uses
`--noise-figure 22`. Multipath uses
`--ground-reflection 0.7 --reflector 40.06,-88.25,250,6`. Each column uses
the same IQ files and counts timestamped DF17 matches to SigMF truth.

| C++ configuration | Baseline (10,400 truth) | Weak (10,122 truth) | Multipath (10,425 truth) |
|---|---:|---:|---:|
| Default | 8,542 | 1,319 | 5,793 |
| `--weak-bits 0` | 8,525 | 1,288 | 5,740 |
| `--no-sequence` | 8,512 | 1,215 | 5,449 |
| `--weak-bits 0 --no-sequence` | 8,462 | 1,103 | 5,234 |
| `--weak-bits 0 --no-sequence --phases 1` | 6,937 | 562 | 3,262 |

At 2.4 MS/s, a half-bit spans just 1.2 input samples. Trying fractional
starts improves the separation of the two halves of each bit. The five-to-one
phase experiment changes C++ preamble and payload evaluation together. The
stock example already interpolates its 2.4 MS/s input to 12 MS/s. A retry
test should ask whether retaining other plausible start times after a CRC
failure improves recovery. [MathWorks receiver documentation](https://www.mathworks.com/help/comm/ug/airplane-tracking-using-ads-b-signals.html)

C++ also models the contributions of adjacent PPM chips to shared samples
with a sequence detector. Turning that detector off cost 344 matches in
multipath. Disabling weak-bit flips alone cost 53.

The default C++ result had zero unmatched DF17 in baseline and weak, and 32
unmatched in multipath, all marked as late copies by the scorer. Disabling
first-arrival timing moved the multipath result to 5,756 matches and 69 late
copies. This is a timestamping effect in addition to the payload problem.
On the baseline seed 421, disabling Doppler left the C++ match count at 2,749.
The historical MathWorks count moved by one on that same control.

### Isolating clipping

Regenerate weak seed 421 as `cf32`. Save a second `cf32` copy with each I and Q
value clipped to `[-1, 1]`. Copy the original metadata for scoring. Both runs
then have the same samples except at the clipping limits, with no integer
quantization in either. C++ recovered 502 of 3,316 DF17 on the unclipped file
and 385 on the clipped copy. Among clean messages at 30 dB or higher, recall
fell from 94/94 to 2/94. The original cu8 case also recovered 2/94 in this
band. The full MATLAB-language profile recovered 530 overall on the unclipped
file and 415 on its clipped copy. Its clean high-SNR result fell from 94/94
to 3/94. Keep an unclipped reference when tuning algorithms against the
simulator, and preserve clipped and quantized cases as receiver stress tests.

## A MATLAB experiment that isolates the changes

[`preambleStudyReceiver`](preambleStudyReceiver.m) is an independent,
toolbox-free DF17 receiver for 2.4 MS/s SigMF. It uses the same input and
Beast scorer as the stock receiver. Both gate options share the phase grid,
peak finder, integrated half-bit decisions and zero CRC requirement. The
strict gate requires every pulse and quiet chip to agree with a hard cut
halfway between their means. The soft gate uses pulse-to-quiet contrast
relative to the block median and requires each pulse to exceed the mean of
the quiet chips. Each gate can use just the strongest phase or try all five
fractions in the selected input sample. These results describe the initial
hard-decision receiver before the profiles above added payload recovery.
The study receiver was tested in GNU Octave 9.4. The stock MathWorks results
come from the earlier R2025b runs.

All four configurations use the same nine recordings and a contrast
threshold of 0.75 times the block median. A DF17 trial is one candidate
phase that reaches the CRC check. Multiple trials can belong to the same
received reply.

| Gate and timing | Baseline matched of 10,400 | Weak matched of 10,122 | Multipath matched of 10,425 | Weak DF17 trials |
|---|---:|---:|---:|---:|
| Strict, best phase | 7,400 | 657 | 4,247 | 1,314 |
| Strict, up to five phases | 7,715 | 751 | 4,479 | 2,669 |
| Soft, best phase | 8,407 | 966 | 5,017 | 9,082 |
| Soft, up to five phases | 8,459 | 1,076 | 5,176 | 24,160 |

Baseline and weak runs had zero unmatched DF17. The multipath runs had 4,
5, 25 and 37 unmatched outputs in table order, all classified as late
copies. Softer gating and phase retries can recover an echo copy while the
direct reply still fails. Track timing and late copies alongside recall.

The gate change alone recovered 309 more replies at the best phase. Timing
retries then recovered another 110. Among clean 10–15 dB replies, the two
changes together increased recall from 260 to 462 of 913. The extra recovery
cost about 18 times as many DF17 trials. A separate 12-second cu8 noise-only
control at the weak scenario's noise level produced zero DF17 outputs from
4,322 CRC trials with the soft gate and five phases. Longer and more varied
noise and interference controls are needed to bound the false-accept rate.

On weak seed 421, raising the contrast threshold from 0.75 to 1.00 times
the block median took the soft/five-phase receiver from 7,818 to 4,659
DF17 trials and from 299 to 298 matches. Both runs had zero unmatched
DF17. This single-seed sweep identifies a threshold worth evaluating on
held-out recordings before setting a stock receiver default.

The two changes should first be tested separately on the stock example.
Keep peak selection and CRC unchanged when testing the preamble gate. Then
hold the gate fixed and try nearby phases for otherwise rejected payloads,
retaining at most one CRC-passing answer per candidate. Use SigMF truth to
track clean and collided DF17 recall by SNR, unmatched outputs, and late
copies. Report candidate and CRC trial counts as well as recall. Keep
sequence decoding as a separate multipath experiment. An unrestricted
single-bit repair would obscure whether changes to the gate and timing
actually improved recovery.

## Reproduce the experiments

Generate the IQ as described in the [comparison guide](README.md#scenario-matrix).
For each case, use `--duration 6 --tail 1 --rate 2400000 --format cu8
--aircraft 150` and repeat with `--seed 421`, `422` and `423`. Use the same
file for all C++ configurations. Pass the switches in the table to
`adsb-demod BASE.sigmf-meta --beast BASE.VARIANT.beast`. Score each Beast
output with the existing DF17 scorer.

```matlab
addpath('bench/matlab');             % from the repository root
testDecodeSigmf;
testPreambleStudyReceiver;
base = 'core/build/matlab-comparison/weak-421';
for gate = {'strict', 'soft'}
    for retry = [false true]
        receiver = preambleStudyReceiver(gate{1}, retry);
        name = sprintf('%s.%s-%d', base, gate{1}, retry);
        decodeSigmf([base '.sigmf-meta'], [name '.beast'], receiver);
        disp(receiver.Statistics());
    end
end
```

```sh
python3 core/scripts/iq-score.py BASE.sigmf-meta BASE.soft-1.beast --df 17 --json
```

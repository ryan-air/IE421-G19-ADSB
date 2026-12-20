# Team Roles and How We Work

IE 421 **Group 09**. Our primary goal is to find and validate more aircraft signals in recorded noise and interference. See the [current plan](README_UPDATES.md#current-analytics-plan), the [professor's research tracker](PROFESSOR_FEEDBACK.md), and the [build and test guide](SETUP.md).

## Where we are

| Area | Current evidence |
|---|---|
| Synthetic RF | `adsb-iqsynth` generates seeded multi-aircraft 1090 MHz IQ with Doppler, multipath, refraction, optional transmit-antenna and terrain effects, collisions and receiver impairments. [Scenarios and truth](REPRODUCING.md#synthetic-iq-generator) |
| Single-channel capture | The C++ receiver matched 95.82% of readsb's frames and 98.42% of DF17 overall on the November 30 recording. The [MATLAB comparison](bench/matlab/README.md) distinguishes front-end losses, timing, and repair. [Capture results](REPRODUCING.md#november-30-real-iq-results) |
| Paired receivers | Ryan and Philip's frame union and aligned magnitude diversity have capture results. Aniket's offline timing calibration, coherent phase scan, and two-element angular projection have synthetic validation. The [December 14 helicopter replay](bench/coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows) added 62 broadcasts. Absolute bearing still needs independent calibration. [Paired replay](REPRODUCING.md#december-8-paired-capture) · [Coherent study](bench/coherent/README.md) |
| Track-aided recovery | Bounded weak-bit repair exists and wider track-aided repair is experimental. Track motion and independently corroborated candidates are evaluated separately. [Position and repair study](core/bench/POSITION_PRIOR.md) |
| Skyline and demo UI | Aniket connected the original Spring 2025 Group 05 GUI to decoded IQ replay and the paced IQ track feed. The [December 14 camera fit](bench/coherent/SKYLINE.md) uses three other aircraft to check a possible N4174L sighting. Independent visual identification remains open. [Group 09 dashboard](bench/group05/README.md) |
| Feed infrastructure | The tested feed, replay, gateway and historical latency benchmarks support reproducible track delivery. [Gateway](gateway/README.md) · [Historical benchmark](bench/results/legacy-baseline/README.md) |

## Roles

These are the existing team assignments. Coordinate cross-role experiments with the relevant owners.

### Role 1: RF and demodulation (Aniket, Philip)

1. Compare incremental weak-signal gains on controlled synthetic impairments and held-out real IQ. Keep the clean baseline and score weak-bit, track-aided repair, timing changes and cancellation separately.
2. Extend paired IQ analysis from frame union and magnitude diversity to calibrated complex-channel steering and direction checks. Capture array geometry, RF settings and clock reference with each run.
3. Develop the fleet IQ generator and frequency-stability study together. Validate waveform and propagation controls with readsb and MATLAB. Use longer captures and versioned aircraft metadata to estimate offset and drift by aircraft and operator.

Start with [core RF tools](core/README.md#synthetic-iq-workstream-a-readme_updatesmd-224), [MATLAB studies](bench/matlab/README.md), and the [paired-capture methods](REPRODUCING.md#december-8-paired-capture).

### Role 2: Decoder, track state, exchange data (Daniel)

- Maintain Mode S/ADS-B decoding, CPR, surveillance accuracy fields and cross-checks against readsb and pyModeS.
- Verify which TC19, TC29 and Comm-B fields provide maneuver or selected-state evidence. Evaluate track priors on held-out data and coordinate the aircraft metadata join with Role 1.
- The exchange-feed extension remains part of the earlier design. See [the prior workstreams](README_UPDATES.md#earlier-engineering-plan).

### Role 3: Feed transports and verification (Ryan)

- Maintain deterministic replay, A/B frame arbitration, track feed, test oracles and correctness checks.
- Support the RF work with reproducible data paths, capture provenance and cross-decoder checks. Keep transport and host performance results available for infrastructure work.

### Role 4: Measurement, isolation, UI, report (open)

- Verify skyline camera timestamps and geometry, establish independent labels, and score aircraft detection and track association. Philip has contributed to the RF replay pilot.
- Use the [Group 09 dashboard](bench/group05/README.md#launch) for the demo. Check the [recorded RF measurements](bench/group05/README.md#full-pass-rf-statistics) and distinguish provisional camera matches from verified identities.
- Coordinate the demo with Role 1. Use its calibrated beamforming comparison
  and site RF ray trace alongside receiver and channel counts and identities,
  SNR, carrier frequency estimates and standard deviation for the displayed
  aircraft. [Demo measurements](REPRODUCING.md#rf-evidence-for-the-skyline-demo)
- Maintain the [final report](README.md), [engineering notes](REPORT.md) and [reproduction guide](REPRODUCING.md). Explore U55C vision acceleration once a labeled detector baseline exists.

### Shared

- Write your [individual contribution](README.md#team-contributions) in your own words. Link one technical decision to the code, test or measurement that supports it.
- Record evidence and assumptions in the [research tracker](PROFESSOR_FEEDBACK.md).
- Keep raw recordings and private access links out of Git. Record session, checksum, window, and clock/source metadata needed for reproducibility.
- Report valid transmissions and distinct aircraft, alongside false or unresolved additions. Distinguish synthetic truth, real-capture corroboration, and provisional video alignment.

---

## How to contribute

**Nobody pushes to `main` directly.** Every change goes through a pull request, which **all three other teammates review**. After everyone has approved and CI is green, **an approving reviewer merges it.**

### 1. Start from an up-to-date `main`

```bash
git checkout main
git pull origin main
git checkout -b demod/synthetic-iq          # role/topic, short and descriptive
```

Branch names: `<area>/<topic>`, for example `demod/synthetic-iq`, `decoder/tc31`, `feed/shm-ring`, `report/tail-analysis`.

### 2. Make the change, with tests

- **Code changes need tests:**
  - decoder changes need test vectors;
  - feed or engine changes need unit tests, plus an end-to-end check where it applies.
- **Run the checks** from [SETUP.md](SETUP.md) before pushing:
  - the C++ tests in at least the `debug` and `asan` presets;
  - the gateway tests if you touched `gateway/`;
  - `python3 protocol/gen.py --check` if you touched the protocol.
- **CI builds with GCC and Clang at `-Werror`.** GCC catches warnings Clang does not, so if you develop on a Mac, expect CI to flag a few.
- **Feed format changes:** edit `protocol/schema/feed_v1.json` only, then run `python3 protocol/gen.py`. Never edit the generated files.
- **Never commit** secrets, `.env` files, large recordings, or build output.

### 3. Commit

Small, focused commits with a message that says what changed and why:

```bash
git add -p                                   # review each hunk you stage
git commit -m "Add a synthetic IQ generator with ground truth" -m "Generates 2 MS/s IQ for Mode S frames from adsb-synth traffic ..."
```

The first line is a short summary in the imperative ("Add …", "Fix …"). After a blank line, explain what changed and why: what you measured, and what you checked.

### 4. Push and open a pull request

```bash
git push -u origin demod/synthetic-iq
gh pr create --base main --fill             # or open it on github.com
```

In the PR description, include a plain-language summary of what changed and why, followed by the technical details:

- how you tested it (commands, results, numbers with their caveats);
- anything reviewers should look at closely, and anything not done yet.

Request a review from all three other teammates.

### 5. Review

- **Everyone else reviews every PR,** within about two days if possible. Read the diff, run it locally if it touches something you know, and either approve or leave specific comments.
- **The author answers every comment,** pushes fixes to the same branch, and re-requests review.
- **Approve when:**
  - the change does what the description says;
  - it has tests;
  - CI is green;
  - you would be comfortable maintaining it.

### 6. Merge

- **Who merges:** once **all three reviewers have approved** and **CI is green**, one of the reviewers merges.
- **How:** use **"Squash and merge"**, so `main` gets one clean commit per change.
- **After merging:** delete the branch.

If `main` moved while your PR was open, update your branch before the merge:

```bash
git checkout demod/synthetic-iq
git fetch origin
git rebase origin/main                       # fix any conflicts, rerun the tests
git push --force-with-lease
```

### Rules of thumb

- **Keep PRs small.** One feature or fix per PR is much easier to review than a month of work at once.
- **Ask before taking work in someone else's role.** If you are blocked on another role, say so in the PR or on Discord.
- **Report numbers with context.** Identify the recording or seed, input formats, decoder revisions, flags, matching tolerance and the comparison reference.

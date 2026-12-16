# Observed flight corridor and paired MATLAB IQ

The first implementation replays a short westbound corridor from the
December 9 skyline capture, encodes fresh DF17 position and velocity
messages, and renders each transmission at two configured receiver
positions. Use the exact transmitted messages to test diversity and
strong-over-weak interference cancellation. Add a measured antenna
configuration when the site and RF-chain calibration are available.

The first replay, paired writer, and collision check are implemented.
The weak-only control verifies that the same weak packets can be decoded
with their original noise when the strong emissions are absent.
[Paired receiver workflow](WAVEFORM_GENERATOR.md#paired-receivers-and-observed-tracks)

## Pilot source and first fixture

Replaying the individual RX1 and RX2 Beast files from the 104.17-second
skyline pilot yielded 22,183 unique DF17 receptions in their deduplicated
union. The receivers were decoded with weak-bit repair disabled. Decoding
the union yielded 6,935 global position reports and 7,181 TC19 subtype 1
ground-velocity reports. The importer kept the capture-relative time origin.
The first Beast timestamp was 31,262 ticks and the imported first timestamp
was 0.002605166 s.

Use relative IQ time throughout. The capture filenames label the start in
an unspecified timezone. The table describes the two tracks found in a
geometry scan of global airborne position reports spanning seconds 30–60.
The scan started from the tracks' fitted direction and position at 45 s,
and considered a corridor centered within 50 km of Midway and below
16,000 ft. It allowed a maximum 2-second position gap and grouped tracks
by direction within 12°, cross-track distance within 3 km, and along-track
separation within 30 km. The candidate is a westbound observed corridor.
Runway and arrival or departure labels require additional track evidence.

| Track | Global position fixes, seconds 28–62 | Largest gap | Ground track | Median reported altitude | Fit ground speed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Westbound 1 | 45 | 1.92 s | 270.09° | 775 ft | 66.4 m/s |
| Westbound 2 | 55 | 1.65 s | 270.22° | 3,375 ft | 88.5 m/s |

Use seconds 40–50 for the first export and the surrounding observations for
interpolation and motion checks. Produce a natural-cadence fixture and a
separate fixture with one deliberately timed overlap. The initial paths
and spacing come directly from the observations. Corridor population,
arrival/departure rates, and traffic mix can be fitted after more passes
are available. The local pilot summary is at
`core/build/box-skyline-pilot/replay-summary.json`.

## Scene and receiver interface

```mermaid
flowchart TD
    A["Clean RX1/RX2 decodes"] --> B["Tracks and active windows"]
    B --> C["Shared DF17 transmissions"]
    C --> D["RX1 propagation and IQ"]
    C --> E["RX2 propagation and IQ"]
    D --> F["Paired files and event truth"]
    E --> F
```

| Stage | Proposed interface and ownership |
| --- | --- |
| Track extraction | Use the per-receiver clean Beast files and the existing Beast import and DF17 decoder. Deduplicate by exact payload and capture-relative time, and retain each packet's source witness. Export fixes in a versioned scene JSON. Record capture member IDs or hashes, decoder revision and flags, time window, origin and fit settings. |
| Track evaluation | Build a trajectory callback plus a per-aircraft active interval table for the existing `Schedule` and `TrajectoryFcn` contracts. A knot carries capture-relative time, latitude, longitude, reported altitude/source, and any trustworthy velocity. Use capture times for fitting and scene-relative seconds for rendering. |
| Transmission planning | Refactor `generateAdsbFleetSigmf` so a private planner evaluates aircraft state, assigns the synthetic address, alternates CPR parity, and creates the payload, chip pattern and transmit phase once. Carry a stable integer `event_id` with each planned emission. Keep aircraft RF draws, schedule jitter and receiver noise on separate seeded streams. |
| Receiver rendering | A paired entry point, provisionally `generateAdsbPairSigmf`, accepts one scene and two receiver configurations. Apply receiver-specific propagation and render each with the existing aperture integrator. Use the single-receiver and explicit-packet entry points as regression fixtures. |
| Publication | Write `rx1.sigmf-data` and `rx1.sigmf-meta`, their RX2 counterparts, and a small scene manifest into a staging directory, then publish the directory as a unit. Use one ordinary single-channel SigMF recording per receiver for compatibility with current tools. |

### Track rules

- Require global airborne CPR fixes in the first fixture. Keep timestamps
  sorted and deduplicated, screen impossible steps and split gaps above
  two seconds. Require support on both sides of a scheduled message.
- Use linear interpolation for the first pass and compare its velocity
  with nearby TC19 ground velocity. Smooth only where needed to suppress
  position quantization and stop across gaps. Use a single differentiable
  track fit for reported velocity and propagation Doppler once supported
  by the data. Check held-out position errors and peak radial velocity
  against the linear reference before selecting the fit.
- Use one geographic origin for both channels. Convert source positions
  to a shared local frame, retaining their geographic position for CPR
  encoding. Keep reported barometric altitude explicit. Use it as a
  geometry proxy in the first scene and record that assumption. Apply a
  separate geometric-height model when the necessary inputs are available.
- Emit only inside each aircraft's supported active intervals. Use the
  existing jittered position and velocity schedule for the first fixture.
  Treat interval distributions from decoded real frames as observed
  reception cadence, which includes dropped or missed packets. For an
  overlap fixture, shift one scheduled arrival using a known direct-path
  delay, then keep the chosen transmissions and payloads in the truth.

### Receiver geometry and clock

Each receiver configuration carries its east, north and up position in the
common frame, delay, gain, phase at the reference frequency, oscillator
offset/drift and noise setting. The pair shares transmitter power, carrier
offset, drift and transmit phase. Set shared transmitter power relative to
one reference channel and fit inter-channel gain separately. Use distinct
receiver noise seeds. The independent one-channel presets fit marginal
levels, so assigning an independent transmit power from each preset would
change the shared event.

For path length `R_i` and radial rate `Rdot_i`, the direct arrival is
`tx_s + R_i/c` and the geometric Doppler is `-Rdot_i/lambda`.
Apply propagation phase `-2*pi*R_i/lambda` and the configured receiver
phase separately. Keep physical arrival, RF-chain group delay and ADC
sample origin explicit. At the same physical epoch, identical receiver
oscillators give relative propagation phase
`-2*pi*(R_2-R_1)/lambda` before receiver calibration. A known unequal-range
fixture fixes the sign before using phase for steering.

Start with a common ideal sample clock. Derive both sample coordinates
from their channel arrival times and use one sample count large enough for
both channels' last echo. Use `cf32_le` at 2.4 MS/s. A 10-second pair is
about 384 MB of IQ before metadata and the tail. Add independently
configured ADC offset and drift after geometry and phase tests pass.
Define positive ADC ppm as a faster clock, with more samples elapsed at a
given physical time. Evaluate the fitted complex waveform at the physical
time of each receiver's ADC aperture. Use a fractional-delay estimator on
decoded packets when assessing real channels.
Use the clock conventions already exercised by the C++ simulator and
`iq-score.py --clock-metrics`. [Clock implementation](../../core/src/sim/iq.cpp)

Use a documented illustrative baseline for the first synthetic geometry
fixture. Real coherent steering depends on surveyed antenna positions and
orientation, relative RF phase, group delay and gain, and repeatable
relative oscillator behavior. The December 9 pilot measured 83.3 ns p99
agreement among inlier timestamp anchors. That number characterizes the
decoded timestamps. Measure phase separately on strong, unclipped exact
payload pairs with fractional timing alignment. Compare phase residuals
on held-out tracks after fitting the RF-chain terms. Run real magnitude
diversity while measured phase calibration is pending.
[Paired RF requirements](../../core/bench/RF_FUSION_REQUIREMENTS.md)

### Truth and writer tests

Each channel annotation carries `event_id`, shared payload and transmit
time, that channel's direct arrival in physical seconds, fractional
sample position, carrier offset, path amplitudes and phases, plus overlap
state. Record overlap partner IDs, onset separation and interferer power
relative to the target for the controlled fixture. Scope collision labels
to actual path windows at each receiver. Match repeated payloads by
timestamp or event ID, since identical payload bytes can recur.

The pair manifest carries scene seed, source window, receiver configs,
capture profile version, scene origin, sample rate and count, and file
names. Check that both metadata files map to the same shared event list,
that their dataset sizes agree, and that staged files are cleaned up on
a failed write. Preserve readability by the existing C++ demodulator and
SigMF scorer.

## Build and measure

| Order | Deliverable | Pass condition |
| --- | --- | --- |
| 1 | Trajectory loader and one-channel corridor replay | Both tracks render only within their supported intervals. C++ decodes noise-free DF17 frames and the positions agree with the input within the encoding tolerance. Radio timestamps agree with the selected arrival reference. |
| 2 | Shared transmission planner and paired export | Equal-geometry, noise-free channels are byte-identical. Moving RX2 in a fixture changes arrival delay, gain, Doppler and phase with the expected sign. Repeated payloads retain distinct event IDs. Seeded noise differs by receiver and reproduces across chunk sizes. Existing one-channel fixtures are byte-identical to their baselines. |
| 3 | Corridor pair with measured RF levels and a forced collision | Run RX1, RX2, exact-frame union and existing magnitude diversity. Use unclipped strong-over-weak cases at several offsets covering the preamble and payload. Report exact recoveries, lost baseline frames and unmatched outputs. Add coherent combining with known synthetic calibration as a control. |
| 4 | Fit and compare against real captures | Use Dec 8 paired windows for RF fitting. Measure per-track amplitude residuals against range/elevation, and add inter-channel gain variation and echo paths only where estimable. Check frozen settings on unused Dec 9 IQ windows and report the limits of any date/session overlap with development. Compare real recoveries using independent corroboration and report unmatched candidates separately. |

Compare received-level percentiles by distance/elevation, carrier residuals,
detected inter-arrival times and observed overlap counts. The current
profiles match typical levels but have an upper-decile gap on the
tested seed. Measure the strong-signal tail and relative channel levels
before using the corridor scene to rank receivers. Keep the existing C++
generator as a comparison for horizon, refraction and clock effects.
[Fitting a local RF profile](WAVEFORM_GENERATOR.md#workbench-scenario)

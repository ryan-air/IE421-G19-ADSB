# Recording-level RF analysis

Start with one continuous complex-IQ stream per receiver channel. The analyzer
decodes the recording with bit repair disabled and reports the individual-channel
DF17 union for every aircraft, including arrivals after the beginning of the
file. Quiet single-channel recordings produce an empty track map. Site data
is optional for SNR and relative phase.

## Import a recording in the browser

Open **Analyze your recording** in Beamforming Lab, or **Analyze IQ with
beamforming** in the local IQ Workbench. For a standalone workbench, build
`adsb-demod`, `adsb-carrier`, `adsb-beast-import`, and `adsb-decode` from this
checkout and run `python3 bench/iq-gui/server.py --build core/build/release`.
Open [the recording importer](http://127.0.0.1:8765/beam.html). The analyzer
requires NumPy in the Python environment that runs the workbench.

Choose one raw IQ file or one matched SigMF metadata/data pair per channel
(up to 1 GiB of samples per channel). Raw files need their sample format and
rate. Enter the recorded tuning center for absolute received-frequency
estimates, or clear it to get offsets only. For paired IQ, select overlapping
recordings from synchronized channels and leave delay blank to estimate it
from shared messages. Choose **Analyze recording**, then an aircraft and reply.
The steered SNR uses prior shared replies from that aircraft. The report covers
the individual-channel decode union. The bundled pass comparisons additionally
scan for beam-only decodes. Decoded Beast/ADSBREC feeds support track replay
and lack the complex samples required for these RF measurements.

The workbench discards its input copies after analysis. The JSON download
retains the measured results. The CLI below also handles larger recordings.
Pass `--carrier` for carrier fits and, for raw IQ, `--center-hz` to record the
tuned frequency.

### Open a large local capture on the dashboard

For captures above the upload limit, prepare the recordings from disk. This
example uses the December 14 three-stream ZIP and the default dashboard build.
Run the commands from the project root with the dashboard prepared.

```sh
capture=20261214T192114.916818175
raw=data/local-recordings/$capture
mkdir -p "$raw"
unzip -n "${capture}_3rx_4kvideo_helicopters-selected.zip" -d "$raw"
tools=core/build/manual-run/core/tools
runs=core/build/spring-dashboard-bundle/workbench-runs
python3 bench/iq-gui/prepare_recording.py "$raw/${capture}_rx1.dat" \
  --rx2 "$raw/${capture}_rx2.dat" --format sc16q11 --rate 2400000 \
  --label 'December 14 · RX1 + RX2' --capture-day 2026-12-14 --tools "$tools" --output "$runs"
python3 bench/iq-gui/prepare_recording.py "$raw/${capture}_RX_RTLSDR1.dat" \
  --format cu8 --rate 2400000 --label 'December 14 · RTL-SDR' \
  --capture-day 2026-12-14 --tools "$tools" --output "$runs"
```

Choose **Replay and labs → Import recording → Prepared recordings** on the
dashboard. Open the pair for RX1 map playback with both channels' per-reply
SNR, phase steering and carrier offsets. The RTL-SDR entry has its own map
and RF measurements. The map supplies the usual aircraft selection, conflict
display and Kalman forecasts. In the standalone Workbench, use its configured
`--output` directory for `--output` above.

The preparation command prints the completed run directory. It includes an
ADSBREC replay, Beast frames, decoded JSONL and six-second forecast scores
for each input. The first channel's replay is named `scenario.adsbrec`.
Prepared entries remain available after restarting the Workbench.

## Measure individual channels and a steered sum

Build the receiver tools once. Use Python 3 with NumPy. Orientation fitting
also uses SciPy. The commands below run from the repository root.

```sh
cmake -S core -B core/build/release -DCMAKE_BUILD_TYPE=Release
cmake --build core/build/release --target adsb-demod adsb-beast-import adsb-decode
tools=core/build/release/tools
python3 bench/coherent/analyze_recording.py A.sigmf-meta --rx2 B.sigmf-meta \
  --tools "$tools" --output pair.json
python3 bench/coherent/analyze_recording.py A.sigmf-meta --tools "$tools" --output single.json
python3 bench/coherent/analyze_recording.py A.dat --rx2 B.dat --format sc16q11 --rate 2400000 \
  --tools "$tools" --output raw-pair.json
```

SigMF inputs supply their own datatype and rate. Each input must contain one
continuous, headerless channel and use its sibling data file. Raw inputs use
the command's common format and rate. Supported raw formats are cu8, cs8,
cs16, sc16q11 and cf32. Rates follow the demodulator's 1.9–100 MS/s range.
The two channels may have different lengths and must share the same sample
rate. Paired reports score their common time span. IQ is memory-mapped.
Decoded frames, fixes and the output report occupy memory proportional to
the traffic in the recording.

The analyzer estimates RX2's integer delay from payloads decoded exactly once
in each stream. It requires 12 shared anchors and checks timing residuals in
four successive groups. For known synchronous sample starts, pass
`--rx2-delay-samples 0`. Positive delay means the signal occurs later in
RX2. A supplied delay is checked against available unique anchors. Split at
gaps, clock resets or changing delays. A constant-delay check requires
representative traffic throughout the interval and cannot establish timing
during silent gaps. Single-channel analysis is also available for independent
receivers. Each report records ordered IQ hashes, decoder hash, sample format,
rate, sample counts, timing source, and the number of timing anchors.

In `tracks[ICAO].events`, `tick` is the aligned 12 MHz radio time and
`decodedChannels` lists the independent decodes. `channelSnrDb` is in input
order. Each 120 µs frame is compared with a guard of approximately 133 µs
ending 8 µs before the frame. The four guard blocks must each agree within a
factor of two with the preceding noise reference. The reference uses at most
4,096 samples from up to one previous second and refreshes every 10 ms. A
positive noise-subtracted frame power gives the SNR estimate. Concurrent
traffic can contribute energy. Missing reference, truncated buffers or
unusable guards produce nulls.

A track needs three earlier, shared phase pilots at least 1 ms old within the
preceding 12 s, with at least 10 dB on both channels. The circular mean must
have magnitude at least 0.6. The prior phase and noise-scaled channel weights
are applied to the current event, and the beam noise floor is estimated
after combining. The report records measured phase, applied RX2 phase and
beam SNR independently of channel decoding. These measurements score bursts
already found in the individual-channel union. Use the [beam scan](README.md)
to test additional decodes on combined IQ.

## Validate orientation on unseen aircraft or another recording

```sh
python3 bench/coherent/fit_recording.py pair.json installation.json fit.json --spacing-m 2.5
python3 bench/coherent/fit_recording.py pair.json installation.json transfer.json \
  --spacing-m 2.5 --validation another-pair.json
```

Supply the approximate spacing for this installation. The site object contains
`rx1` as [latitude degrees, longitude degrees, WGS84 ellipsoid height meters],
`baroToEllipsoidOffsetM` as the correction added to aircraft barometric
altitude in meters, and `source` describing the geometry and datum. An
installation profile can be reused across captures of the same site, wiring,
tuning and phase reference. If the profile includes `inputs`, both raw IQ
hashes must match the recording in order.

Fits use quality-gated shared bursts with interpolated airborne fixes at most
five seconds apart and eight eligible replies per aircraft. By default every
fourth eligible ICAO in sorted order is held out. Specify `--holdout ICAO` to
reserve one named aircraft. With `--validation`, the second capture supplies
all scored tracks, and those aircraft are excluded from training. Reuse of
either raw IQ hash across the split is rejected. Use genuinely disjoint RF
intervals. The CLI cannot identify common samples inside differently cut
files. At least two training aircraft and one validation aircraft must qualify.

The level and free-tilt fits each use one frozen hardware offset. Their
held-out wrapped phase errors can be compared to the training-only
constant-phase control. A hardware retune or changed cable can invalidate
transfer. The reported errors are phase errors in degrees. Interpreting
absolute bearing requires an independent geometry check and resolving spatial
aliases.

## Which lab antenna was RX1?

The [two-session fit](fit_antenna_order.py) favors **RX1 at B (right shelf)
and RX2 at A (left)**. Relative to B, the working horizontal position of A
is about **1.97 m east and 3.41 m south**, or 3.94 m at 150° true. This is
the mean of the two fitted horizontal vectors, rounded. The photo estimates
gave 3.76 m at 152.4° from B to A. The labels rely on the photo identifying
which antenna was southeast and on the wiring remaining unchanged.

| Training session | Aircraft | Bursts | East (m) | North (m) | Up (m) | Horizontal (m) | Bearing | Phase offset |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Dec 9, 25 files per channel | 224 | 66,965 | +1.973 | −3.421 | +0.069 | 3.949 | 150.03° | −100.5° |
| Dec 14, full pair | 36 | 7,905 | +1.962 | −3.407 | +0.049 | 3.932 | 150.05° | −91.3° |

Each row below freezes the fitted vector and hardware offset, then tests on
the other date. Three aircraft addresses appeared in both training sets.
We excluded them from each test. Errors in degrees are the median across
aircraft of each aircraft's median absolute wrapped phase error.

| Train → test | Test aircraft | Bursts | B → A | A → B | Exact reversal | Constant phase |
|---|---:|---:|---:|---:|---:|---:|
| Dec 9 → Dec 14 | 33 | 7,166 | **26.5°** | 85.2° | 87.7° | 89.4° |
| Dec 14 → Dec 9 | 221 | 65,667 | **19.8°** | 82.0° | 92.8° | 79.1° |

### Method and limits

We used the same [shared burst filters](fit_recording.py) as above, including
eight eligible bursts per aircraft within a file. We pooled each date and
gave each aircraft equal total weight. The sightlines use the original
site point and zero barometric correction. The photo fit moved by up to
9 m under different assumptions. This sensitivity does not bound absolute
position error. A common translation of the antennas largely cancels out
of the phase difference, so we retain the existing site coordinates.

For ordinary I + jQ samples, a shorter path to RX2 advances its phase.
We predict the angle of RX2 × conjugate(RX1) as one hardware offset plus
2π times the projection of the RX1-to-RX2 vector toward the aircraft in
1090 MHz wavelengths. As an independent check on the I/Q sign, we compared
carrier offsets within each aircraft between the highest and lowest fifths
of predicted Doppler. On Dec 14 the changes agreed in sign for 13 of 13
aircraft on RX1 and 12 of 13 on RX2. We required 30 carrier estimates with
coherence ≥0.9 and at least 200 Hz between Doppler percentiles 20 and 80.
Doppler uses the six-second centered range change with fix gaps ≤5 s.

The [earlier fit](TRACK_PASS.md#inferring-the-rx1-to-rx2-direction-from-aircraft)
limited the length to within 10% of 3.048 m, excluding the solution above.
Here each order gets half the compass centered on its approximate photo
bearing, 2–5 m horizontal spacing and ±2 m vertical displacement. We
maximize circular concentration after removing the geometric phase.
A Fourier grid locates candidate peaks at 6.25 cm horizontal and 20 cm
vertical intervals. We refine up to 12 peaks per half using unbinned
sightlines. The residual circular mean supplies the hardware offset.
The exact reversal and constant controls each fit their own offset on
training data.

Repeating the search after omitting each successive quarter of sorted
aircraft addresses preserved the order in all eight fits. All four Dec 9
subsets gave 3.948–3.952 m. One Dec 14 subset found a competing phase
wrap at 4.42 m and 137.7° with 62.5° test error. The other three gave
3.92–3.94 m and 19.3–21.8° test error. Multipath, uneven sky coverage,
aircraft heights and antenna phase centers limit physical accuracy.
Treat the small vertical component as unresolved. A cable trace and
direct spacing and height measurements would independently check the fit.
Multiple bearings can still produce the same phase on a single pair.

### Repeat with local reports

Use the [Dec 14 prepared pair](#open-a-large-local-capture-on-the-dashboard)
as `run` and the [Dec 9 analysis directory](DEC09_BATCH.md#reproduce-from-verified-local-files)
as `out`. Supply only non-overlapping files from a common installation
with stable channel order and one phase reference per session. The program
checks the reference site binding and rejects repeated channel hashes.
It writes a separate local report and leaves the site and steering unchanged.

```sh
python3 bench/coherent/fit_antenna_order.py \
  --site data/local-recordings/20261214T192114.916818175/site.json \
  --reference "$run/beam.json" --comparison "$out"/beam/*.json \
  --ab-deg 332.385 --output data/local-recordings/antenna-order.json
```

## Export propagation paths

```sh
node bench/coherent/export_pass_paths.mjs pair.json installation.json '*' paths.geojson
node bench/coherent/export_pass_paths.mjs pair.json installation.json ICAO paths.geojson --reflections
```

Use a six-digit aircraft address or quote the wildcard for all tracks. Each
positioned event produces a direct GeoJSON line with range, travel time and
site look angles. Events without bracketing fixes increment `missingFixes`.
For optional single-bounce paths, supply the height and bounds of a documented
horizontal reflecting surface in the local east/north/up frame as described
in the [site field reference](TRACK_PASS.md#survey-input-for-bearings-and-paths).
Only specular points inside its bounds generate reflected features. Exports
contain precise site and aircraft coordinates. All ray lengths and delays
are geometric model outputs.

## Checks on recorded IQ

The analyzer covered 1,629 union events from 89 aircraft on a ten-second
December 8 cf32 SigMF pair, with 398 usable beam SNR estimates. The RX1-only
run covered 1,267 events from 76 aircraft. On a 104-second December 9
sc16q11 pair it covered 26,525 union events from 185 aircraft, with 5,438
usable beam estimates. Of those 26,525 events, 23,016 had bracketed fixes
for direct-path export.

For a separate-file transfer check within the December 9 installation, the
104-second pair provided 27 training aircraft. An earlier, disjoint 20-second
excerpt provided 19 held-out aircraft and 569 scored bursts. With the common
site point and approximate 3.048 m spacing, median aircraft-level phase
errors were 38.2° for the level fit, 71.0° for the flexible fit, and 80.6°
for the constant-phase control. This retrospective result uses one installation
and session. The [different aircraft split](TRACK_PASS.md#inferring-the-rx1-to-rx2-direction-from-aircraft)
illustrates how the outcome changes with validation coverage.

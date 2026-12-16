# Comparing the C++ and MATLAB IQ generators

**Use a fixed transmission schedule to compare generators. Use the same
SigMF recording to compare receivers.** A seed repeats a run within one
generator. The same seed in C++ and MATLAB produces different aircraft,
message times, noise and interference.

| Question | Experiment |
|---|---|
| Does a decoder change recover more valid frames? | Replay the same `.sigmf-data` and `.sigmf-meta` pair through both versions. Report DF17 matches, misses and unmatched outputs by signal strength and collision status. |
| Do both generators model the same transmissions consistently? | Render the [nine scheduled replies](../iq-scenarios/collision-and-horizon.csv) in both, compare their annotations, then decode both with the same receiver. |
| How does decoding behave in varied traffic? | Use **Busy airspace** across several seeds. Report each generator's message mix and how many transmissions made it into the waveform. |
| Can I analyze samples someone generated in MATLAB? | [Import the two files](USER_GUIDE.md#import-a-recording) with the C++ tools. MATLAB is optional for analysis. |

## What changes when you switch generators

Both Workbench generators simulate aircraft at different positions and
altitudes, radial Doppler, transmitter offset, drift and jitter, ground and
fixed reflections, overlapping replies, antenna shadowing, terrain, receiver
clock error, thermal noise, DC offset and I/Q imbalance. They model
refraction with an effective Earth radius and horizon loss. Weather-specific
attenuation remains a research question. Both write SigMF truth and support
`cu8`, `cs8`, `cs16` and `cf32` in the UI.

| Behavior | C++ | MATLAB |
|---|---|---|
| Seeded traffic | Airborne and surface traffic, climbs, descents and turns. Includes identification, position, velocity, DF11 and DF4/DF5 replies. Mode A/C is optional. | Airborne position and velocity DF17 messages with constant velocity per aircraft. The standalone API also accepts a trajectory function. |
| Very weak transmissions | By default, omits a message from samples and truth if its **strongest path** is below −15 dB SNR. The CLI exposes `--min-snr`. | Keeps the scheduled emissions in truth even at very low SNR. |
| Carrier phase | Draws a starting phase per message and sets the frequency of each path for that burst. | Starts from a phase per aircraft and integrates oscillator drift within a burst. |
| Collision flag | Detects overlap of the full rendered spans, including delays. | Checks individual path intervals for overlap. The flags can differ for separated echoes. |
| Additional controls | The CLI exposes sample-clock drift separately from local oscillator drift. | The Workbench can use measured RX1 or RX2 profiles at 2.4 MS/s. The [paired API](../matlab/generateAdsbPairSigmf.m) generates two channels from shared emissions. The Workbench handles one channel per run. |

**For weak-signal experiments**, record the cutoff and check the emitted
and rendered counts before interpreting recovery. The SigMF field
`adsb:snr_db` describes the direct path. A stronger echo can keep a message
in C++ even when its direct path is below the cutoff. To retain more weak
messages, lower `--min-snr` on the [C++ command line](../../REPRODUCING.md#synthetic-iq-generator)
and check that both truth files contain the intended transmissions.

## Measured results

These local synthetic runs used revision `366d5fc`, MATLAB R2025b and
the same baseline C++ decoder (`adsb-demod`) for every recording. The
percentages describe recovery of **rendered DF17 messages**. A miss is a
truth message the receiver failed to recover. An unmatched output is a
decoded message with no matching truth event.

### Fixed schedule

The two presets use the same four aircraft and nine replies. **Radio horizon**
raises the effective Earth radius factor from 4/3 to 3. Both generators
produced the same set of recovered replies for each preset.

| Preset | Matched on C++ IQ | Matched on MATLAB IQ | Misses per run | Unmatched outputs per run |
|---|---:|---:|---:|---:|
| Scheduled collisions | 6/9 | 6/9 | 3 | 0 |
| Radio horizon | 7/9 | 7/9 | 2 | 0 |

Both missed the overlapping replies from `A00002` at 800.020 and 1,100.000 ms.
The extra recovery was the low aircraft `A00003` at 300 ms. Its modeled
direct-path SNR rose from 6.97 to 29.05 dB.

Across both presets, the largest absolute differences between corresponding
truth annotations were about 0.0000463 samples in arrival position,
0.00049 Hz in Doppler, 0.005 dB in SNR and 0.046 m in range. All collision
flags agreed. These differences include metadata rounding. The sample files
differed. The two cases establish agreement on these scenarios only.
Validation against real radio captures is a separate experiment.

### Seeded traffic

Both runs used **Busy airspace** with 150 aircraft, 10 seconds of traffic,
a one-second noise tail, seed 421, 2.4 MS/s and `cu8`. The results illustrate
how the workload changes. **The recovery rates cannot rank the generators or
receivers** because the messages and interference differ.

| Metric | C++ IQ | MATLAB IQ |
|---|---:|---:|
| Distinct aircraft in rendered truth | 128 | 150 |
| Transmissions before filtering, all formats | 8,529 | 5,994 |
| Rendered messages, all formats | 7,176 | 5,994 |
| Messages flagged as collided, all formats | 1,059 | 868 |
| DF17 matched / rendered | 4,097 / 5,138 | 5,080 / 5,994 |
| DF17 recovery | 79.7% | 84.8% |
| Unmatched DF17 outputs | 0 | 0 |

C++ omitted 1,353 weak transmissions and rendered 2,038 non-DF17 messages.
MATLAB rendered only DF17 in this preset, including 158 messages below
−15 dB direct-path SNR. Counts of aircraft in truth describe the generated
recording. Count unique aircraft in the decoder output separately.

## Reproduce and inspect

1. [Build and launch the Workbench](USER_GUIDE.md#build-and-launch). Use
   [local MATLAB](USER_GUIDE.md#enable-matlab) for fresh MATLAB generation
   or import the corresponding saved pairs. Leave timing retry off.
2. For each generator run **Scheduled collisions**, **Radio horizon** and
   **Busy airspace** with their unedited Workbench defaults. Use the default
   fixed reflector, no terrain grid and no measured profile. Save each run's
   `scenario.sigmf-meta`, `scenario.sigmf-data`, `cpp.beast` and `cpp.json`
   together. Keep `settings.json` for generated runs.
3. Inspect `global["adsb:stats"]` and count distinct `adsb:icao` values in
   `annotations`. In `cpp.json`, `df.DF17` holds the matched and truth counts
   and `false` counts unmatched outputs. The Workbench uses
   [iq-score.py](../../core/scripts/iq-score.py) with `--df 17 --clock-metrics`.
4. For the fixed schedules, match annotations by payload and transmit time
   relative to the start of the scene. Subtract
   `global["adsb:generator"]["start_rx_ns"]` from C++ `adsb:tx_ns`. MATLAB
   already reports relative time. Payloads repeat, so matching by payload
   alone can hide which reply was missed. Use `adsb:sample_pos` to compare
   arrival positions and to match timestamped Beast frames.

The [C++ preset tests](test_presets.py) check exact match counts. The
[MATLAB workflow](../matlab/README.md#check-matlab-waveforms-with-c)
checks minimum recovery on the two scheduled recordings. Both check for
zero unmatched outputs. The seeded results and annotation differences
above are observations from this revision, outside those automated checks.

For implementation details see the [Workbench presets](server.py),
[C++ fleet](../../core/src/sim/synth.cpp), [C++ waveform](../../core/src/sim/iq.cpp),
[MATLAB scenario adapter](../matlab/runAdsbScenarioSigmf.m) and
[MATLAB waveform](../matlab/generateAdsbFleetSigmf.m).

## Open research questions

- Can a common fleet schedule preserve trajectories, message types and
  weak emissions across both generators? Exposing the C++ cutoff in the
  Workbench would make the retained truth easier to compare.
- Can C++ reproduce the measured receiver profiles and paired IQ scenarios
  available in MATLAB? Check channel delay, gain and phase against known inputs.
- How well do simulated flight corridors and signal levels match held-out
  observations? See the [professor's research tracker](../../PROFESSOR_FEEDBACK.md#3-multi-aircraft-signal-generator-and-frequency-study)
  for the proposed flight-path and weather studies.

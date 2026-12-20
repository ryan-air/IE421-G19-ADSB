# ADS-B IQ Workbench user guide

Use the workbench to answer a question like **“If four aircraft send nine
messages, which ones reach the decoder?”** The generator creates the complex
radio samples (IQ) a receiver would see and a list of what each aircraft
sent. The decoder gets the samples. The scorer checks its answers against
that list, called *truth*. Everything in the first exercise runs locally.

[Build and launch](#build-and-launch) · [First experiment](#first-experiment) ·
[Import IQ](#import-a-recording) · [MATLAB](#enable-matlab) · [Fleet and channel](#design-a-scenario) ·
[Results](#read-and-save-results) · [Dashboard](#open-the-workbench-in-group-05) ·
[Troubleshooting](#troubleshooting)

## Build and launch

The Workbench is included on `main`. If you already have the current checkout,
start in its root directory. For a fresh checkout, run

```bash
git clone --branch main https://github.com/ryan-air/IE421-G19-ADSB.git adsb-workbench
cd adsb-workbench
```

Run all shell commands from the repository root on macOS or Linux. You need
CMake 3.24+, a C++20 compiler, Python 3.9+ and a browser. See [team setup](../../SETUP.md#2-install-prerequisites)
for platform instructions. The first run uses C++ and the Python standard
library. MATLAB, Node, an SDR, captures and a database are optional.

**First launch.** Build the five tools in an isolated directory so this
exercise leaves the project's full test build alone. Stop if a command fails.

```bash
cmake -S core -B core/build/workbench -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF
cmake --build core/build/workbench --parallel 4 --target adsb-iqsynth adsb-demod adsb-carrier adsb-beast-import adsb-publish
python3 bench/iq-gui/server.py --build core/build/workbench
```

Keep the terminal open. Visit [http://127.0.0.1:8765/](http://127.0.0.1:8765/).
Look for **Scenario builder** and **Ready to run**. For subsequent launches
repeat just the Python command. Stop the server with **Ctrl+C** after a run finishes.

**Already built the release preset?** Run `python3 bench/iq-gui/server.py`
and omit `--build core/build/workbench` throughout this guide. For replay,
substitute `core/build/release/tools` for `core/build/workbench/tools`.

## First experiment

1. Leave **IQ source** set to **C++ generator**. Set **Scenario preset**
   to **Scheduled collisions**. The [schedule](../iq-scenarios/collision-and-horizon.csv)
   includes isolated messages and replies that arrive close together.
2. Click **Run scenario**. Wait for **C++ generator · Complete**. Save
   `settings.json` and `cpp.json` in a folder named `collisions`.
3. Select **Radio horizon** and run again. This keeps the same messages and
   changes the effective Earth radius factor from 4/3 to 3. Save this result
   in a separate folder.
4. Compare **Matched DF17** and **Unmatched**. Expand **C++ matches by signal
   strength** to see clean and overlapping messages separately.

These are reference results with the unedited C++ presets.

| Preset | Rendered | Collided | Matched DF17 | Unmatched |
| --- | ---: | ---: | ---: | ---: |
| Scheduled collisions | 9 | 4 | 6 / 9 | 0 |
| Radio horizon | 9 | 4 | 7 / 9 | 0 |

The low aircraft was beyond the modeled radio horizon in the first run.
The second setting reduced its loss enough to recover one more reply.
The exercise tests a model assumption. It does not establish a local weather
condition or predict the reception rate of an actual installation.

## Import a recording

**You can analyze MATLAB-generated IQ without installing MATLAB.** Ask the
person who generated the waveform for both SigMF files from the same run.

1. Under **IQ source**, choose **Import IQ recording**.
2. Drop both files together or select them in the file picker. The base names
   must match, for example `flight.sigmf-meta` and `flight.sigmf-data`. Check
   the sample format, rate, duration and truth indicator before continuing.
3. Select any receiver comparisons and click **Analyze recording**. The server
   saves a local copy and runs the C++ decoder on the original samples.
4. With the project's transmission annotations, compare matched and unmatched
   DF17 frames. Without truth, the page shows decoded counts only. The map
   needs receiver and aircraft coordinates. Replay needs decoded frames and
   `adsb-beast-import`. To compare a teammate's MATLAB receiver results,
   select their timestamped `.beast` output for the same annotated recording
   under **Score a MATLAB Beast file**.

Import one continuous channel starting at sample zero, with no headers or
trailers. Supported SigMF types are `cu8`, `ci8`, `ci16_le` and `cf32_le` at
2–12 MS/s. The limits are 1 GiB of IQ and 32 MiB of metadata. Import each
receiver separately for individual results. Use the [paired analysis](../../REPRODUCING.md#offline-ab-iq-diversity)
for combined RX1/RX2 recovery.

**If you only have settings**, use **Open saved settings** with `settings.json`
or `matlab-scenario.json`. When MATLAB is unavailable, **Use C++ settings**
lets you generate new samples from compatible settings. Scheduled scenarios
keep the specified replies. Seeded traffic and the resulting
waveforms can differ. For exact comparisons, MATLAB capture profiles or
missing terrain grids, choose **Import original IQ** and supply the pair.

## Enable MATLAB

**C++ generator** is the default. When `./start.sh` finds MATLAB, it enables
**MATLAB generator** in the **IQ source** menu. The launcher checks for
`matlab` on your `PATH` first, then looks for the newest MATLAB release in
`/Applications`, `~/Applications`, `/usr/local/MATLAB`, `/opt/MATLAB` and
`~/MATLAB`. If you install MATLAB or change your `PATH` while the dashboard
is running, run `./stop.sh` and then `./start.sh`. The startup log lists the
selected executable. MATLAB starts only when you run a MATLAB scenario.

For the standalone Workbench, restart the server with the path to a licensed MATLAB executable.
For example, on macOS with R2025b installed in Applications, run

```bash
python3 bench/iq-gui/server.py --build core/build/workbench \
  --matlab "/Applications/MATLAB_R2025b.app/bin/matlab"
```

If MATLAB is on your shell path, use `--matlab "$(command -v matlab)"`.
Reload the page. Open the first run's `settings.json` with **Open saved settings**,
then change **IQ source** to **MATLAB generator** and run again. Loading settings
also restores the saved generator, so make the switch last.

**MATLAB generator · Complete** confirms that MATLAB produced the IQ. The
**C++** row under **Receiver** identifies the decoder used for both runs.
The project uses a custom base MATLAB waveform generator. For direct MATLAB
calls and tests, see [Waveform generation](../matlab/WAVEFORM_GENERATOR.md).

To compare **receivers**, keep the same IQ and metadata together. Run the
[MATLAB receiver adapter](../matlab/README.md#first-comparison) on that pair,
then use **Score a MATLAB Beast file** on the original results page. The stock
receiver uses Communications Toolbox and example helpers at 2.4 MS/s. For
readsb, launch with `--readsb /path/to/readsb` (v3.16.21), choose `cu8` or
`cs16` at 2,400,000 samples/s and check **Compare with readsb** in **Receiver**.

## Design a scenario

**For N aircraft**, start with **Busy airspace**. Set **Aircraft** to 12,
**Duration (s)** to 10 and **Seed** to 421. Run once, then change just the
aircraft count. For a repeatable comparison within a generator keep the
seed fixed. For a comparison between generators use scheduled replies.
Each generator has its own seeded fleet model. The [generator comparison](GENERATOR_COMPARISON.md)
shows how the traffic mix and weak-signal cutoff affect the scores.

| Tab | What to try |
| --- | --- |
| Traffic | Choose a seeded fleet or scheduled replies. **Add reply** supplies a valid identification message. Give it a transmit time within the run. The row's position and speed control propagation. The payload determines what the decoder reads. |
| Channel | Toggle **Geometry-derived Doppler** to isolate motion. **Independent ground-echo Doppler** compares a moving reflected path with the direct path. Set a nonzero reflection coefficient to see the echo. |
| Transponder | Compare top and belly antennas with fixed fuselage shadow loss. Use **Carrier stability** to study frequency offset and drift over a longer run. |
| Receiver | Compare **Weak signals** with **Busy airspace**, or enable **Compare C++ timing retry** to score a second decoding pass on the same IQ. |

Choose a preset **before** editing fields. Selecting a preset resets its
scenario controls. The **Ground-echo Doppler** preset is a convenient start
for a reflection experiment.

### Use local terrain or an RX profile

Append the flags you need to the server command and reload the page.

- **Terrain with either generator.** Add `--terrain /path/to/region.asc`.
  Select **Channel → Use local terrain elevations**. Supply a north-first
  geographic Esri ASCII elevation grid in metres above sea level covering
  the receiver and flight area. The grid sets receiver ground altitude.
  Antenna height remains above ground. For a controlled example, use the
  [flat and ridge grid recipe](../../REPRODUCING.md#terrain-shadowing).
  The reported coverage counts paths with usable data. Paths crossing
  missing cells retain smooth Earth propagation.
- **Measured receiver characteristics with MATLAB.** Add
  `--capture-profile /path/to/profile.json` alongside `--matlab`. Set the
  sample rate to 2,400,000 and choose **Local RX1 profile** or **Local RX2
  profile** under **Receiver**. The profile supplies noise and, in seeded
  mode, initial signal levels and carrier behavior. The recording still
  contains synthetic traffic. See [profile fitting](../matlab/WAVEFORM_GENERATOR.md#workbench-scenario).

## Read and save results

**Rendered messages** counts signals written to IQ. **Collided messages**
counts transmissions that overlap another signal in time. Some still decode.
**Matched DF17** counts recovered ADS-B extended squitter messages against
the DF17 truth total. A different message type can appear in the recording
without increasing that denominator. **Unmatched** counts decoder outputs
that could not be paired by payload and time. Zero unmatched can coexist
with missed transmissions.

The plot shows where the simulator placed aircraft. The dashboard can plot
only aircraft whose decoded messages provide usable positions and altitudes.

Each run gets a directory under `core/build/iq-gui/`. Use `--output PATH`
to change that location. Download what you need before starting another run.
The page shows the current run and the folders stay on disk after shutdown.

| Keep these files | What you can do with them |
| --- | --- |
| `settings.json`, plus `schedule.csv` for a scheduled run | Reopen the JSON to restore the controls. Keep the same local grid or profile files for repeatability. |
| `scenario.sigmf-data` and `scenario.sigmf-meta` | Analyze IQ with its timing, sample format and transmission truth. Keep the pair together with matching base names. |
| `cpp.beast` and `cpp.json` | Inspect the baseline decoder's timestamped frames. The JSON score needs transmission truth. |
| `matlab-scenario.json` | Repeat a MATLAB generation run with [runAdsbScenarioSigmf](../matlab/WAVEFORM_GENERATOR.md#workbench-scenario). |
| `scenario.adsbrec` | Replay the decoded frames through the gateway. This file appears when the importer is built and the decoder produced frames. |
| `carriers.csv`, `aircraft.csv`, `carrier.json` | Inspect message and aircraft frequency estimates after carrier analysis. |

The planned skyline display pairs the track with an offline beamforming
comparison, a site-specific RF ray trace, and receiver and channel evidence.
SNR and mean carrier frequency with its standard deviation come from the
underlying IQ analysis for a stated interval.
[Demo measurements](../../REPRODUCING.md#rf-evidence-for-the-skyline-demo)

## Open the workbench in Group 05

The [normal Spring dashboard launch](../group05/README.md#launch) starts
the Workbench in the background. Open the dashboard and choose **IQ
Workbench**. The window loads on the first click and retains the run when
you close it.

To replay traffic near the initial Chicago map view:

1. Choose **C++ generator** and **Busy airspace**. In **Traffic**, set
   12 aircraft, 10 seconds, a 9 NM spawn radius, and ground fraction 0.
   In **Channel**, remove the fixed reflector.
2. In **Receiver**, set latitude to 41.88, longitude to −87.63, ADC full
   scale to −40 dBm, and IQ format to `cs16`. Click **Run scenario**.
3. Under **Dashboard replay**, click **Replay this run**. For a saved
   capture, use **Open a map capture**. Choose one file or select both
   SigMF files together. For archives containing several receivers or clips,
   pick the recording you want, then click **Replay file on map**.
4. Watch the dashboard play the recording in real time. It holds the last
   frame when playback ends. Click **Return to usual feed** to restore
   the dashboard’s configured gateway.

The picker accepts up to 32 GiB per upload. It recognizes ADSBREC recordings,
Beast frames, timestamped Box RX1/RX2 captures (SC16Q11 at 2.4 MS/s), and
single-channel SigMF pairs. ZIP and tar archives can contain any of these.
Gzip and bzip2 tar compression are detected from the file contents. For
other headerless IQ, supply the sample rate and any missing sample format.
Large compressed tar files can take several minutes to inspect and decode.
The map centers on the first decoded positions.

The replay uses its own local track feed. The Workbench also offers the
recording as a download. **Ctrl+C** stops the dashboard and Workbench.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Browser cannot connect | Keep the Python terminal running and open the printed local URL. For a busy port, add `--port 8766` and update the viewer's workbench URL if embedded. A restricted shell must allow loopback listeners. |
| Missing tool | Check `core/build/workbench/tools/`. Repeat the build command and point `--build` at its parent directory. |
| MATLAB or terrain is unavailable | Pass the executable or grid at server start, then reload. Check `generator.log` for MATLAB license, batch startup or grid coverage errors. |
| Run too large or timed out | Shorten the duration or lower the rate. The IQ limit is 1 GiB and each external tool has a 180-second timeout. Use one run at a time. |
| No workbench button or a blank panel | Start the normal staged dashboard and look for the Workbench address in the same terminal. If the port is busy, set a different local GROUP05_IQ_WORKBENCH origin when staging. |
| Replay shows no aircraft | Open the map before publishing. Check the feed ports, receiver location and replay filename. A schedule containing only identification messages cannot supply map positions. |

For the full option list run `python3 bench/iq-gui/server.py --help`.
See the [workbench reference](README.md) for the recording contract and the
[Group 05 notes](../group05/README.md) for live and replay integration.

# ADS-B IQ Workbench

Use a browser to configure synthetic 1090 MHz traffic, generate an IQ recording,
and compare decoded DF17 messages against the exact transmission truth. The
workbench runs the repository's release tools on the same computer. The C++
generator uses Python 3.9+ and the release tools. The MATLAB generator uses an
optional local MATLAB installation. Anyone with the C++ tools can
[import MATLAB-generated IQ](USER_GUIDE.md#import-a-recording) without MATLAB.
Choose **Import IQ recording** under **IQ source**, select the matching
`.sigmf-meta` and `.sigmf-data` files together, then click **Analyze recording**.

**[Launch and use the IQ Workbench](USER_GUIDE.md)** for a first-time build,
a nine-message example, a guide to the scores, and a dashboard replay.
The quick start below uses the project's full release build.

## Start the workbench

From the repository root:

```bash
(cd core && cmake --preset release && cmake --build --preset release)
python3 bench/iq-gui/server.py
```

Open http://127.0.0.1:8765. A server started with
`--readsb /path/to/readsb` also offers the pinned v3.16.21 receiver comparison
for 2.4 MS/s cu8 and cs16 files. Use `--build PATH` if the CMake tools are in a
different build directory. Point it to the directory containing `tools/`. To enable the MATLAB generator, pass the path to
the MATLAB executable when starting the server.

```bash
python3 bench/iq-gui/server.py --matlab /path/to/MATLAB/bin/matlab
```

## Set up and compare a run

1. Select **C++ generator** or **MATLAB generator** under **IQ source**, then choose a preset.
   **Radio horizon** and **Carrier stability** keep the selected generator.
2. Edit the values in **Traffic**, **Channel**, **Transponder**, and
   **Receiver**. For a scheduled run, edit the reply rows or add an aircraft
   with an automatically generated DF17 identification frame. Changing a
   reply's physical state controls the propagation, while its DF17 payload
   controls what the receiver decodes.
3. Select **Run scenario**. The results show DF17 matched against SigMF truth,
   unmatched detections, and the positions of the rendered aircraft. To test the
   C++ timing retry, select **Compare C++ timing retry** in **Receiver**.
   The results identify the selected generator separately from the decoder.
4. Download the files beside the results. To reproduce the scenario later,
   open the downloaded `settings.json` with **Open saved settings**. For a paired
   comparison, change one field and keep the seed fixed. Run folders are saved
   under `core/build/iq-gui/`, with a new folder per run. The browser displays
   results for its current run.

The **Carrier stability** preset exercises the frequency estimator against
known synthetic offsets and drifts. The per-message and per-aircraft CSV files
are available in the results. To score MATLAB, take the run's SigMF pair into
the [MATLAB receiver adapter](../matlab/README.md), then select the timestamped
Beast output under **Score a MATLAB Beast file**. The same receiver comparison works with
IQ from either generator.

[Reproduction recipes and scope of the propagation models](../../REPRODUCING.md#synthetic-iq-generator)

## Generator inputs and recording contract

See the [C++ and MATLAB comparison](GENERATOR_COMPARISON.md) for the traffic models, weak-signal cutoff and measured results on both fixed and seeded scenarios.

Both generators accept the seeded fleet controls and the same explicit DF17
schedule. The schedule holds transmit times, positions, velocities, carrier
settings, and exact payload bytes. Use the scheduled mode to compare the
same emissions across generators. Seeded mode is reproducible within each
generator and each uses its own traffic model.

Both generators model geometry-dependent Doppler, Earth curvature, refraction,
horizon loss, ground and fixed reflections, antenna mounting and shadow,
receiver clock error, oscillator drift, noise and I/Q imbalance. C++ also
offers ground traffic and Mode A/C in the UI and sample clock drift on the CLI.
The built-in decoder scores against sample zero so a late echo cannot move
the time reference for the rest of a recording.

To model local terrain, start the server with `--terrain /path/to/region.asc`
and select **Use local terrain elevations** in **Channel**. Supply a geographic
Esri ASCII grid covering the receiver and flight region, with elevations in
metres above sea level. The grid supplies the receiver ground elevation.
**Antenna height** is relative to that ground. Results report how many direct
paths have coverage and how many incurred additional loss. Paths without
coverage use smooth Earth propagation. Keep the grid with your experiment
to reproduce it. Saved settings record the selection and omit the local path.

To use a local RX1 or RX2 profile at 2.4 MS/s, start the server with
`--capture-profile /path/to/local-profile.json` alongside `--matlab`.
A profile supplies receiver noise in both modes and the initial signal levels
and carrier behavior in seeded mode.

Each adapter writes a single-channel `scenario.sigmf-data` and
`scenario.sigmf-meta` recording. C++ decoding, readsb when configured,
carrier analysis and MATLAB Beast scoring consume that same recording
contract. The downloadable `matlab-scenario.json` also runs independently
through `runAdsbScenarioSigmf` in base MATLAB. For observed-track RX1/RX2
recordings, use the standalone paired MATLAB API and score the two SigMF
recordings with the corridor scorer. [MATLAB generation](../matlab/WAVEFORM_GENERATOR.md)

The Workbench analyzes one recording per run. Use the original complex RX
pair for the separate beamforming evaluation and keep each channel's SNR and
carrier estimates with its ID. Terrain and reflector controls supply modeled
paths. The planned skyline demo calls for a site-specific RF ray trace and an
overlay with receiver and channel counts, frequency and frequency spread.
[Demo measurements](../../REPRODUCING.md#rf-evidence-for-the-skyline-demo)

## Optional Group 05 dashboard panel

For a complete sequence with a test gateway and a fleet over Chicago, see
[Open the workbench in Group 05](USER_GUIDE.md#open-the-workbench-in-group-05).

The dashboard runs independently by default. To embed the workbench,
start the workbench with the exact local origin of the dashboard. Include
`--matlab` for MATLAB support and `--terrain` if a local grid is available.

```bash
python3 bench/iq-gui/server.py --dashboard-origin http://127.0.0.1:8001
```

In a separate shell, follow the [Group 05 launch guide](../group05/README.md#launch).
Use this command for its staging step with a fresh destination directory.

```bash
GROUP05_IQ_WORKBENCH=http://127.0.0.1:8765 node bench/group05/prepare.mjs "$run/group05" "$run/staged"
```

Open the dashboard at http://127.0.0.1:8001 and select **IQ Workbench**.
The panel loads on first use and retains the experiment when closed. The
workbench API remains same-origin. Only the configured local dashboard can
frame it. To remove the button, stage again without `GROUP05_IQ_WORKBENCH`.

The panel neither reads nor publishes live tracks. The dashboard can keep
its gateway feed or switch to a database-backed track source independently.
The experiment stays local until you explicitly replay decoded frames. Use
a separate test gateway for synthetic playback to keep live observations clean.

## Replay in the Group 05 viewer

Choose **Busy airspace** for a fleet that broadcasts positions. Both IQ
generators feed the baseline C++ decoder. When the build includes
`adsb-beast-import` and the decoder produces frames, the workbench also
offers **Group 05 replay · scenario.adsbrec**. This recording contains the
decoded `cpp.beast` frames with the receiver coordinates and a
`synthetic-iq` source label. Keep the SigMF pair for signal analysis.

Follow the [Group 05 launch guide](../group05/README.md#launch) to stage
the Spring 2025 viewer and start the gateway and viewer. Open the viewer,
then publish the downloaded file from the repository root in place of the
guide's Chicago recording.

```bash
core/build/release/tools/adsb-publish ~/Downloads/scenario.adsbrec \
  --feed 127.0.0.1:41900 --bind 127.0.0.1 --speed 0.7
```

The workbench plot uses simulated aircraft coordinates. The viewer can
only plot aircraft whose decoded messages provide a usable position and
altitude. A schedule of identification replies alone can score well and
still leave the map empty. The [Group 24 archive workflow](../../REPRODUCING.md#replay-and-iq-into-group-24-postgresql)
can use the same baseline Beast file with an explicit time reference.

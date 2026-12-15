# ADS-B IQ Workbench

Use a browser to configure synthetic 1090 MHz traffic, generate an IQ recording,
and compare decoded DF17 messages against the exact transmission truth. The
workbench runs the repository's release tools on the same computer. The C++
generator uses Python 3 and the release tools. The MATLAB generator uses an
optional local MATLAB installation.

## Start the workbench

From the repository root:

```bash
(cd core && cmake --preset release && cmake --build --preset release)
python3 bench/iq-gui/server.py
```

Open http://127.0.0.1:8765. A server started with
`--readsb /path/to/readsb` also offers the pinned v3.16.21 receiver comparison
for 2.4 MS/s cu8 and cs16 files. Use `--build PATH` if the CMake tools are in a
different build directory. To enable the MATLAB generator, pass the path to
the MATLAB executable when starting the server.

```bash
python3 bench/iq-gui/server.py --matlab /path/to/MATLAB/bin/matlab
```

## Set up and compare a run

1. Select **C++** or **MATLAB** under **IQ generator**, then choose a preset.
   **Radio horizon** and **Carrier stability** select C++ for their specific
   refraction and ADC clock settings.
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

Both generators accept the seeded fleet controls and the same explicit DF17
schedule. The schedule holds transmit times, positions, velocities, carrier
settings, and exact payload bytes. Use the scheduled mode to compare the
same emissions across generators. Seeded mode is reproducible within each
generator and each uses its own traffic model.

The MATLAB controls include aircraft count, receiver position, noise,
ground and fixed reflections, Doppler, carrier offset and drift,
receiver LO drift, DC offset and I/Q imbalance. C++ also exposes its
ground-traffic, Mode A/C and antenna models, effective Earth
factor, horizon loss, and ADC clock settings. The workbench shows the
controls available for the selected generator. The C++ CLI also supports
`--terrain` and `--sample-clock-drift`. Start it with
`--capture-profile /path/to/local-profile.json` alongside `--matlab` to
select a local RX1 or RX2 profile at 2.4 MS/s. A profile supplies receiver
noise in both modes and the initial signal levels and carrier behavior
in seeded mode.

Each adapter writes a single-channel `scenario.sigmf-data` and
`scenario.sigmf-meta` recording. C++ decoding, readsb when configured,
carrier analysis and MATLAB Beast scoring consume that same recording
contract. The downloadable `matlab-scenario.json` also runs independently
through `runAdsbScenarioSigmf` in base MATLAB. For observed-track RX1/RX2
recordings, use the standalone paired MATLAB API and score the two SigMF
recordings with the corridor scorer. [MATLAB generation](../matlab/WAVEFORM_GENERATOR.md)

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

# ADS-B IQ Workbench

Use a browser to configure synthetic 1090 MHz traffic, generate an IQ recording,
and compare decoded DF17 messages against the exact transmission truth. The
workbench runs the repository's release tools on the same computer. Python 3
is the only additional runtime needed for the interface.

## Start the workbench

From the repository root:

```bash
(cd core && cmake --preset release -G Ninja && cmake --build --preset release)
python3 bench/iq-gui/server.py
```

Open http://127.0.0.1:8765. A server started with
`--readsb /path/to/readsb` also offers the pinned v3.16.21 receiver comparison
for 2.4 MS/s cu8 and cs16 files. Use `--build PATH` if the CMake tools are in a
different build directory.

## Set up and compare a run

1. Select a preset such as **Scheduled collisions** or **Radio horizon**.
2. Edit the values in **Traffic**, **Channel**, **Transponder**, and
   **Receiver**. For a scheduled run, edit the reply rows or add an aircraft
   with an automatically generated DF17 identification frame. Changing a
   reply's physical state controls the propagation, while its DF17 payload
   controls what the receiver decodes.
3. Select **Run scenario**. The results show DF17 matched against SigMF truth,
   unmatched detections, and the positions of the rendered aircraft. To test the
   C++ timing retry, select **Compare C++ timing retry** in **Receiver**.
4. Download the files beside the results. To reproduce the scenario later,
   open the downloaded `settings.json` with **Open saved settings**. For a paired
   comparison, change one field and keep the seed fixed. Run folders are saved
   under `core/build/iq-gui/`, with a new folder per run. The browser displays
   results for its current run.

The **Carrier stability** preset exercises the frequency estimator against
known synthetic offsets and drifts. The per-message and per-aircraft CSV files
are available in the results. To score MATLAB, take the run's SigMF pair into
the [MATLAB receiver adapter](../matlab/README.md), then select the timestamped
Beast output under **Score a MATLAB Beast file**. MATLAB is optional.

[Reproduction recipes and scope of the propagation models](../../REPRODUCING.md#synthetic-iq-generator)

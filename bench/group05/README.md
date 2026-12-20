# Group 09 aircraft dashboard

Group 09 added live tracks, recorded flights, forecasts and radio measurements
to the Spring 2025 Cesium tracker by Group 05. The directory name
`bench/group05/` refers to that original tracker. The [source credits](#existing-work-reused)
describe the original renderer and the optional Group 24 PostgreSQL archive.
The [Fall 2025 maps](../../archive/fall-2025/README.md) are separate.

[Launch](#launch) · [Helicopter demo](#helicopter-demo-script) · [IQ Workbench](#iq-workbench-and-feed-replay) · [Beamforming Lab](#beamforming-lab) · [Forecasts](#kalman-forecast-comparison) · [Centennial study](#centennial-collision-replay)

## Launch

On macOS or Linux, install [CMake 3.24+ and a C++20 compiler](../../SETUP.md#2-install-prerequisites),
Python 3.9+, Node.js 22+ with npm, `curl` and `lsof`. From the repository root, run

```bash
./start.sh
```

The first launch downloads the pinned source and dependencies, builds the
C++ tools and stages the dashboard in `core/build/spring-dashboard-bundle/`.
Later launches reuse that copy. The launcher automatically detects
[local MATLAB installations](../iq-gui/USER_GUIDE.md#enable-matlab).

- Open the [helicopter replay](http://127.0.0.1:8001/?demo=helicopters) for a saved pass that needs no radio or database.
- Open the [main map](http://127.0.0.1:8001/) for the usual feed. It needs a publisher or a replay to populate the aircraft list.
- Run `./stop.sh` to stop the background services. Check `core/build/manual-run/services.log` if startup fails.

After pulling viewer changes, a restart alone reuses the existing stage.
If you previously used the default launcher, you can refresh the viewer
and tools without downloading the Group 05 source again. The following
commands keep the old stage and saved Workbench runs in place. Use the
printed path with `./start.sh` to return to the new stage later.

```bash
./stop.sh
base=core/build/manual-run
stage=$(mktemp -d "$base/refresh.XXXXXX")/staged
cmake --build "$base/core" --parallel 4 --target adsb-iqsynth adsb-demod adsb-carrier \
  adsb-beast-import adsb-decode adsb-publish adsb-live
node bench/group05/prepare.mjs "$base/group05" "$stage" --iq-build "$base/core"
echo "$stage"
./start.sh "$stage"
```

For a custom build or an example publisher, follow
[manual setup](#manual-setup-and-test-flight).

## Track sources

The adapter replaces the original 50-aircraft simulation with Group 09’s
WebSocket feed. The dashboard serves the map on port 8001. The gateway on
port 8080 provides tracks and diagnostics. The [database option](POSTGRES.md)
reads positions from Group 24’s archive.

```text
IQ → adsb-demod → Beast → adsb-beast-import → .adsbrec
                  │                             ↓
                  │                        adsb-publish
                  │                             ↓
                  │                       Group 09 gateway → Cesium map
                  └→ Group 24 ingestion → PostgreSQL → Express → Cesium
```

The live path is `adsb-live --iq ... --publish` into the same gateway. Recorded
Beast output from coherent diversity can be substituted for the first Beast
file. The Group 24 loader can preserve its raw payloads, ticks, and Beast
signal bytes in the archive. The track feed exposes ADS-B integrity fields
but carries no per-frame Beast signal byte or upstream RF method flag.
Retain a coherent report and its source Beast alongside the archive for
candidate provenance.

For [RF analysis of your own IQ](../coherent/RECORDINGS.md#import-a-recording-in-the-browser),
install NumPy in the Python environment that runs the Workbench. Open
**Replay and labs → Import recording** and select raw IQ or SigMF from RX1
and optionally a synchronized RX2. One submission starts RX1 map decoding
and RF analysis in parallel. The map starts once its replay is available.
The **Recording analysis** panel shows reply measurements from that same run.
One IQ channel provides individual measurements. Two synchronized channels
can also provide a steered SNR. In **IQ Workbench → Dashboard replay**, IQ
archive members use this flow up to 1 GiB per channel. Selecting a named
`_rx1.dat` member also includes its matching `_rx2.dat` sibling when available.
Beast and ADSBREC imports continue to replay decoded frames.

For the full December 14 capture, [prepare the local files](../coherent/RECORDINGS.md#open-a-large-local-capture-on-the-dashboard)
first. Then choose **Import recording → Prepared recordings** and select the
paired RX1/RX2 or independent RTL-SDR recording. The saved helicopter demo
works without these files.

## IQ Workbench and feed replay

The [launcher](#launch) starts the Workbench at [127.0.0.1:8765](http://127.0.0.1:8765/).
Click **IQ Workbench** on the dashboard to open it. Closing the window
keeps the current experiment running. The server saves results in
`workbench-runs/` inside the staged dashboard.

For a manually prepared dashboard, pass optional arguments such as
`--matlab PATH` after `node "$run/staged/server.js"`. To change the
Workbench port, set `GROUP05_IQ_WORKBENCH` to the desired local origin
when preparing the dashboard.

The dashboard opens on the usual feed. A saved recording link displays **Play saved recording** and waits for a click, including after a reload. The helicopter demo opens in overview and waits for **Play**.

In the Workbench, use **Replay this run** after a completed experiment or
choose **Open a map capture** under **Dashboard replay**. Select a file or
a member of a ZIP or tar archive. Choose **Replay file on map** for Beast
or ADSBREC, or **Load map and RF analysis** for raw IQ or a SigMF pair.

The dashboard plays the recording on a separate local feed and holds the
last frame. Preset passes, imported captures and completed runs share
the playback controls. Use **Pause** or **Play**, drag the recording slider
to seek, or check **Loop** to repeat. **Playback speed** ranges from 0.25×
to 8× and carries through pause, seek and loop. Seeking rebuilds the
aircraft state and keeps the RF and beam overlays on the recording clock.
Click **Return to usual feed** to restore the configured gateway.
[Experiment walkthrough](../iq-gui/USER_GUIDE.md#open-the-workbench-in-the-dashboard)

The dashboard keeps its copy of the selected recording in
`$TMPDIR/spring-dashboard-<uid>/` until **Return to usual feed**, another
replay, or dashboard exit (including Ctrl-C and SIGTERM). Copies left by a
dashboard that was killed are removed when the next one starts. A seek replays
everything before the target at full speed (about 3–9 MB of recording per
second on a laptop), so a late seek in a long recording takes correspondingly longer.

Use `--with-workbench` only when making a portable copy of the dashboard and
its built tools for the same OS and CPU. Use `--without-workbench` for a
dashboard-only stage.

## Beamforming Lab

Choose **Beamforming Lab** in **Replay and labs** or open
[the lab on the local dashboard](http://127.0.0.1:8001/?lab=beamforming).
Adjust array geometry, receive phases and two simulated signal bearings at
1090 MHz. **Return to map** closes the lab and preserves its settings for the
next visit. In MATLAB, run `addpath('bench/matlab')` and `beamformingLab` from
the repository root to open the same controls with MATLAB computing the response.

Choose **Recorded aircraft passes** in the lab to compare the original December 9
experiment with paired excerpts from December 8, 9 and 14. The table
compares each selected aircraft, including passes with no qualifying window.
The dashboard serves saved results and runs the simulator in the browser.
Regenerating the MATLAB cross-checks and opening the standalone MATLAB window
require a local MATLAB installation. Select a track, use **Show track on Spring map**, then reopen
**Beamforming Lab** with that recorded entity selected. **View steered results**
shows the phases used and per-window decode counts. The [offline experiment
and reproduction steps](../coherent/TRACK_PASS.md) describe the controls and
sample-based cross-checks. [Open recorded passes](http://127.0.0.1:8001/?lab=recorded)

### Beamforming replay

On the managed Spring map, choose **Replay beamforming pass**. The standard replay
publisher plays the three study aircraft from the December 9 08:25:43 RX1 recording at 1×. Toggle **Show
measured beamforming** during playback, select a track, or choose **Locate track**.
The marker follows the latest recorded position. Gray means unscored, blue means
the current window has a steering phase, and green means at least one extra reply
has arrived in that window. The panel gives full-window counts and separately
counts additional replies as their recorded times pass. **Return to usual feed**
ends the replay. Importing the identical three-track file or the full reference RX1 decode in the Workbench also
offers the toggle. Other recordings need a corresponding measured report and time
alignment before the overlay can be enabled.

Under **Replay and labs**, choose a **Beamforming pass** before playing. The
recovered-window choices start a few seconds before the first newly scored
window in each paired excerpt. Each has its own RX1 recording, radio clock,
map fixes, candidate checks and RF measurements. The recorded lab also offers
the per-window counts and exact added payloads for each choice.

Open **Replay and labs → Helicopter demo map** to see six-second RX1
forecasts and recovered replies. Use **Next event** to inspect a forecast
or reply, including messages whose markers overlap. Adjust **Playback speed**
while running or paused. **Fit both tracks** returns to the overview.
[Launch the two-helicopter demo](http://127.0.0.1:8001/?demo=helicopters).

#### Helicopter demo script

1. Drag **Recording time** to about **160.7 s**. The blue track (N4174L)
   shows **+9** and the green track (N145MC) shows **+16**.
2. Under **Inspect a forecast or extra reply**, select
   **N4174L · 173.079 s · Equal-weight reply**. The blue counter advances
   to **+10** and the green counter reaches **+26**. The orange marker
   shows the estimated position interpolated between nearby fixes.
3. Click **Fit both tracks** to return to the overview. The **62 extra replies**
   split into **+20** for N4174L and **+42** for N145MC. If you see only
   20 replies in total, [refresh the staged dashboard](#launch).

The map and [full-pass presentation](../../DEMO.md) include both the
original 20 recoveries and the 42 from the
[follow-up experiment](../coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows).
Across IQ seconds 24–288, the two C++ single-channel decodes contained 745 distinct
DF17 replies from these helicopters. The two experiments added 62, including
27 position reports, bringing the total to 807 (+8.3%). MATLAB repeated
all 62 on the same combined samples and one on RX2 alone.
[Recount the full pass with Python](../../DEMO_EVIDENCE.md#how-the-helicopter-counts-were-checked).

Select a reply to see how the map placed its marker. Of the 62 markers,
16 use decoded positions and 43 interpolate between nearby fixes. Three
fall in gaps where the map shows the last known fix and how old it is.

Choose **Dec 14 · N4174L and N145MC** for the two-helicopter map replay.
Each aircraft’s recorded-pass view shows six-second Kalman endpoint errors on
the three receivers and weighted-beam decodes on the paired Pluto channels.
The two recorded-pass views cover the original 19 qualifying windows.
[N4174L dashboard](http://127.0.0.1:8001/?lab=recorded&recording=dec14-helicopters&track=A4F110)
and [N145MC dashboard](http://127.0.0.1:8001/?lab=recorded&recording=dec14-helicopters&track=A0B659).

In the original 08:25:43 replay, AAL2814 and RPA4543 use a phase prediction updated every second. Over 12 scored
windows each, the tracked beam added four and eleven replies respectively beyond
either receiver, and missed two and four from the receiver union. ENY3429 retains
its fixed-phase result of six additional replies. The overlay reads the
paired-IQ analysis from the [stored report](../matlab/beamforming/dec09-later.json).
The publisher uses the [RX1 recording](../coherent/dec09-later-rx1.adsbrec), created
from the RX1 member identified in the [experiment notes](../coherent/TRACK_PASS.md)
using `adsb-demod --format sc16q11 --rate 2400000 --weak-bits 0` and filtering DF17s to the report's three aircraft with
[`pass_replay_fixture.py`](../coherent/pass_replay_fixture.py) before Beast import.
A SHA-256 match identifies the replay. Its first 12 MHz
radio tick aligns the publisher clock with the excerpt's sample time.

For a reply in the current six-second window, the panel shows its payload,
aligned radio time, decoding channel(s) or beam addition, and RX1 / RX2 / beam
SNR. A dash means the local estimator or steering reference was unavailable.
Full-window medians use the same replies on all displayed paths. Both IQ
channels belong to one Pluto+. The optional `--beam-site SURVEY.json` argument
to `prepare.mjs` validates the survey against the December 9 08:25:43
recording and copies the site into that report. Keep this stage private.
[Measurement method, results and survey fields](../coherent/TRACK_PASS.md#per-reply-rf-evidence)

## Centennial collision replay

This separate [replay study](CENTENNIAL_DATA.md) uses FAA ADS-B positions
for N280KL and N416DJ. The [replay code](centennial-track.mjs) evaluates
the final minute at one-second intervals using only reports available
at each tick. **Recorded** follows the two aircraft. **Avoidance** assumes
N280KL starts a turn immediately at the first modeled alert while N416DJ
stays on its recorded path. The simulated turn cannot establish what
the pilots would have done or whether the collision was avoidable.

The standard launcher does not stage this prototype. Check its data and
trajectory calculations offline from the repository root with

```bash
node --test bench/group05/centennial-*.test.mjs bench/group05/conflict-model.test.mjs
```

## Aircraft type filter

Open **Settings → Aircraft Type Filter** to see the number of aircraft in
each available category. Check one or more categories to show their tracks,
prediction cones, forecasts and conflicts. **Show All** or clearing the
last check restores every track. Counts include the controlled conflict
pair when enabled. A checked category stays listed at zero while its
aircraft are absent, including during a replay seek.

An exact type in the original Group 05 lookup takes priority. Otherwise the filter
uses the transmitted ADS-B category, including small, large, high-vortex
large, heavy and high performance. These classes alone cannot establish
jet propulsion or military use. **Unknown** covers tracks with neither a
recognized type nor a supported broadcast category.

## Kalman forecast comparison

Kalman forecasts run by default, including while the panel is collapsed.
A background worker calculates six-second forecasts for every eligible airborne
aircraft in the feed. The map draws paths and endpoint rings for aircraft whose
latest horizontal position is within 10 nautical miles (18.52 km) of the ground
point under the screen center and matches the aircraft type filter. Panning
updates the overlay from the latest forecast batch. If the screen center points
at the sky, nearby paths clear until the globe is centered again.
Choose an aircraft under **Forecast details** for its probability, or **Zoom to
forecast** to center its path. Other nearby aircraft keep their paths.
With an empty feed, start a capture replay in IQ Workbench or choose **Sample
turn (simulated)**. With a populated feed, the aircraft type filter also affects
which tracks are available. Constant velocity can start from one position with
ground speed and track, or from two recent position reports. The panel
compares six-second constant-velocity and turn-aware Kalman forecasts and
shows their nominal 95% endpoint radii. The turn-aware filter uses recent
position and velocity reports. A new tab opened during a Workbench replay
joins that recording automatically. The replay gateway sends snapshots sampled
once per event-time second from the preceding 20 seconds, then sends the current
aircraft table. Allow about three seconds for catch-up. Tracks with too few
recent reports can still show only the constant-velocity forecast.

For tracks with enough recent reports, the panel also gives each selected
filter's estimated chance of coming within 100 horizontal metres of its
six-second endpoint. The fraction beside the percentage counts hits and trials
in the matching RX1 replay group. Altitude is outside this measure. The drawn
rings still use each filter's nominal 95% radius. [Scoring method and validation](../results/kalman-forecast-pilots/flight-observations.md)

The surface filter uses surface positions and movement reports. Select an
airborne aircraft under **Forecast details** to inspect its experimental
five-minute projection and receiver-relative Doppler at +6 s. Workbench
replays automatically request supplemental observations from the current
publisher. Legacy publishers supply the fields carried by their track feed.
[Model inputs, replay scores, and limitations](../results/kalman-forecast-pilots/flight-observations.md)

The dashboard gateway removes an airborne marker and its forecast selection once
its last accepted position is more than 15 seconds old in feed event time. The
next accepted position restores it, including a repeated fix at the same coordinates
with an updated publisher. Ground tracks are exempt. The raw track book continues
to follow the publisher during these gaps.

For a standalone recording publisher, start the receiving gateway with
`--replay-history` before playback. Workbench enables this automatically.

The sample and comparison overlays are drawn locally in Cesium. They do not
produce feed traffic or contribute to the dashboard’s collision score.

Chicago airborne forecasts also evaluate published airway, SID and STAR legs against recent ground tracks. Selecting a matching aircraft shows its route-conditioned alternative in the Kalman panel. The bundled FAA cycles cover October 29 through the December 24, 2026 changeover. [Coverage, vectoring rules and replay comparison](../results/kalman-forecast-pilots/chicago-routes.md)

## Manual setup and test flight

Use this alternative to [the launcher](#launch) for a fresh copy of the
viewer and a synthetic Chicago flight. Stop an existing launch with
`./stop.sh` first to free the ports. Run from the repository root in Bash.

```bash
run=$(mktemp -d /tmp/adsb-group05.XXXXXX)
python3 bench/group05/fetch-source.py "$run/group05"
npm --prefix "$run/group05" ci --ignore-scripts --no-audit --no-fund

cmake -S core -B "$run/core" -DADSB_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build "$run/core" --parallel 4 --target adsb-iqsynth adsb-demod adsb-carrier \
  adsb-beast-import adsb-decode adsb-publish adsb-live adsb-synth
ADSB_BUILD="$run/core" node --test --test-timeout 120000 bench/group05/*.test.mjs
node bench/group05/prepare.mjs "$run/group05" "$run/staged" --iq-build "$run/core"
tools="$run/core/tools"
"$tools/adsb-iqsynth" -o "$run/chicago" --receiver 41.88,-87.63 \
  --aircraft 12 --duration 12 --seed 421 --max-range 9 --ground 0 \
  --full-scale -40 --format cf32 --threads 4
"$tools/adsb-demod" "$run/chicago.sigmf-meta" --beast "$run/chicago.beast"
"$tools/adsb-beast-import" "$run/chicago.beast" -o "$run/chicago.adsbrec" \
  --receiver 41.88,-87.63 --start 2026-12-15T18:00:00Z

node gateway/bin/adsb-gateway.mjs --replay-history --feed 127.0.0.1:41900 &
gateway_pid=$!
PORT=8001 node "$run/staged/server.js" &
gui_pid=$!
trap 'kill "$gui_pid" "$gateway_pid" 2>/dev/null || true' EXIT

# Open http://127.0.0.1:8001/ and keep this shell open during playback.
"$tools/adsb-publish" "$run/chicago.adsbrec" --feed 127.0.0.1:41900 \
  --bind 127.0.0.1 --speed 0.7
```

The two Node processes run in the background until you exit this shell.
Use `--no-flush` for a demo that holds the final scene after the replay. Without
it, the default replay sends deletes and the tracker clears the aircraft.
Restart the publisher to replay again. For direct, live-style IQ with the same
GUI and gateway:

```bash
"$tools/adsb-live" --iq "$run/chicago.sigmf-meta" --receiver 41.88,-87.63 \
  --publish 127.0.0.1:41900
```

The demo defaults to [Esri World Imagery](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer)
with attribution. An optional `CESIUM_ION_TOKEN` uses the original Cesium ion
imagery. Stage with `GROUP05_OFFLINE_IMAGERY=1` for bundled Natural Earth.
The stage uses Group 05's original cargo model as its generic marker. Set
`GROUP05_TYPE_LOOKUP=/path/to/types.json` at staging time to use a local
JSON object of uppercase ICAO address to type designator, such as
`{"A0481C":"B738"}`. Keep registry data outside this checkout. The pinned
[tar1090 registry](../../REPRODUCING.md#atsc-receiver-calibration) provides
those fields. Group 05's existing table maps known designators to its
original categories. The [aircraft type filter](#aircraft-type-filter)
also works without a lookup file.

For the recorded demo, open
`http://127.0.0.1:8001/?replay=1&conflict=1` while replay runs. The checkbox
adds a clearly labeled pair of synthetic head-on aircraft to demonstrate
the conflict panel. Synthetic and recorded aircraft are compared separately.
The staged CPA check includes head-on traffic, evaluates up to the selected
prediction horizon, applies the distance threshold, and converts metres to
nautical miles for display. It checks pairs across the demo's track set
and displays a heuristic score. This small replay visualization has no
operational collision-warning validation.

To replay the [synthetic coherent study](../coherent/README.md#reproduce),
keep the manual setup's `run` and `tools` variables and activate the study's
Python environment. Generate the fixtures once, then import the combined
Beast stream for seed 31 through the same decoder and track engine.

```bash
coherent_results="$run/coherent-results"
python3 bench/coherent/run.py "$tools" "$coherent_results"
"$tools/adsb-beast-import" "$coherent_results/equal-31/result/combined.beast" \
  -o "$run/coherent.adsbrec" --receiver 40.04,-88.28
"$tools/adsb-publish" "$run/coherent.adsbrec" --feed 127.0.0.1:41900 \
  --bind 127.0.0.1 --speed 0.2
```

For Group 24 archiving, use the same `chicago.beast`, an explicit first-frame
UTC anchor, and `--raw --ticks` as in [PR #58](https://github.com/ryan-air/IE421-G19-ADSB/pull/58).
Run the existing loader against a disposable database. The browser connects
only to the Group 09 gateway.

## Semantics and verification

- The adapter carries the exact wire event timestamp as a decimal string of
  nanoseconds, separate from browser receipt time. Radio-clock replay and
  live host-clock time have different origins. The displayed positions follow
  the publisher's paced state updates. Group 24 anchors Beast to UTC
  separately. The GUI does not extrapolate observed positions between updates.
- ICAO, callsign, track, heading reference, speed, vertical rate, altitude
  and its reference come from the track feed. Unknown callsigns display
  the identifier. An absent position or altitude is withheld. Missing
  kinematics suppress the cone and conflict inputs for that track. The
  original renderer plots both pressure and GNSS altitude as height after
  converting feet to metres. Preserve the source reference for interpretation.
- The aircraft filter applies immediately, even on a paused replay.
  Only pairs of visible aircraft contribute to the conflict list and lines.
- The existing feed client applies snapshots and track deletes, and the
  adapter removes expired or evicted entities and cones. Feed status is
  displayed in the GUI. Group 05's optional anomaly service and simulation
  timer are outside the adapted feed path.
- The adapter unit tests cover field precision, invalid positions, and missing
  kinematics. Chromium verified 11 simultaneous aircraft, labels, Cesium
  entity coordinates, repeated movement with advancing wire event time, and
  replay-end deletion using the actual Group 05 application. The same 829
  decoded messages from 12 aircraft loaded into disposable PostgreSQL through
  Group 24. A separate paced-IQ test also showed 11 simultaneous aircraft.
  The 222-event coherent fixture from PR #59 also replayed and showed four
  simultaneous positioned aircraft at the browser check. No physical
  receiver was used.
- A 20-second real RX2 excerpt already recorded on the Pluto+ yielded
  7,921 Beast messages for 88 addresses, all loaded in a disposable Group
  24 PostgreSQL database. Chromium displayed positioned aircraft from
  that excerpt with satellite tiles and the original type filters. The
  separate controlled head-on pair verified the conflict panel.

With the gateway and GUI still running and no active publisher, reproduce
the optional Chromium check and capture a screenshot:

```bash
npm install --prefix "$run/browser" --no-audit --no-fund playwright@1.66.0
"$run/browser/node_modules/.bin/playwright" install chromium --only-shell
PLAYWRIGHT_DIR="$run/browser" node bench/group05/check-browser.mjs \
  "$tools" "$run/chicago.adsbrec" "$run/group05.png"
```

## Full pass RF statistics

The [December 14 measurements](../matlab/beamforming/dec14-helicopters-rf.jsonl)
cover IQ seconds 24–288. RX1 and RX2 are two channels on one Pluto+ radio.
Of N4174L’s 497 distinct C++ decodes, RX1 alone heard 44, RX2 alone heard
309 and both heard 144. For N145MC those counts were 201, 12 and 35.

| Aircraft | Channel | Mean SNR (dB) | SNR samples | Mean received carrier (Hz) | Sample SD (Hz) | High-confidence fits / all fits |
|---|---|---:|---:|---:|---:|---:|
| N4174L | RX1 | 25.4 | 377 | 1,089,977,944 | 2,695 | 0 / 188 |
| N4174L | RX2 | 30.3 | 383 | 1,089,977,983 | 1,722 | 0 / 453 |
| N145MC | RX1 | 28.2 | 114 | 1,089,970,674 | 193 | 236 / 236 |
| N145MC | RX2 | 19.5 | 120 | 1,089,970,689 | 163 | 45 / 47 |

These summaries use [the viewer’s statistics function](../matlab/beamforming/replay-rf.mjs)
over the full interval. Each mean uses all available measurements for its
channel. A high-confidence carrier fit needs coherence ≥ 0.9 and a fit
standard error ≤ 300 Hz. **No N4174L fit met both criteria.** Received
frequencies include Doppler and receiver oscillator error.

In **Recorded aircraft passes**, choose **Reply by IQ time** to inspect
individual estimates and six-second window statistics. The original
[19 scored windows](../coherent/DEC14.md#helicopter-replay-results)
added 20 replies. The follow-up study recovered [42 more](../coherent/DEC14.md#geometry-steering-in-the-69-skipped-helicopter-windows)
from windows that used the December 9 antenna geometry estimate.

The separate [skyline study](../coherent/SKYLINE.md#camera-fit-and-candidate-checks)
compares N4174L’s projected trajectory with a moving light. The standard
helicopter map shows the radio replay only. The light's identification
remains provisional. The [site model](../coherent/TRACK_PASS.md#per-reply-rf-evidence)
requires separate checks for absolute bearing and reflections.

## Existing work reused

- **Spring 2025 Group 05**, Jonathan Wang, Maison Wu, Bartu Koksal and Kaan
  Yigit. [University Box source](https://uofi.box.com/s/qqd16fa4m19wyxwuj3we8ispogu9pxbg),
  `group_05_project-main.zip`, file version `2949181057590`. Box reports archive
  SHA-1 `0b636349aa7a927da952df1ef0de39f13362276a`. The selective download emits
  per-entry SHA-256 checksums. Original tracker SHA-256 is
  `90247ce45184f9403def6983dea2eb14eeedb8a5fa7264ba99d4a5bf0955547a`.
  No Git origin or revision was in the inspected source. `package.json`
  declares ISC. There is no standalone license in the archive listing or
  separate verified license for the model asset. The launcher keeps the
  source and assets in an ignored build directory. Manual staging can use
  an external directory. The staging edits target `server.js`,
  `public/index.html` and `public/atc_collision_tracker.js`; `config-fetch.js`
  and the fallback aircraft model are used unchanged.
- **Group 24**, Aadyanth Rao and Aryan Patel. [Pinned checkout](https://github.com/AadyanthRao/IE421_ADSB_DB/tree/5d6e62636cffc9cdd92f693c209b1a7f7e6702db).
  `converter/src/beast2parquet.cpp`, `db/load_parquet.py`, `db/schema.sql`
  and `db/post_load.sql` are used unchanged from a separate checkout.
  No top-level license grant was found at that revision.
- **Group 09.** Ryan Santosh's C++ decoder, recording tools, publisher, gateway
  and browser feed expose live and replayed tracks. Philip Westling's RF
  validation and diversity work inform the upstream pipeline. Aniket's [PR #58](https://github.com/ryan-air/IE421-G19-ADSB/pull/58)
  covers Group 24 archival compatibility and [PR #59](https://github.com/ryan-air/IE421-G19-ADSB/pull/59)
  covers coherent DF17 output. The original integration used the Beast and track
  interfaces at `6fc4f5e`. See [repository attribution](../../NOTICE)
  and [Apache-2.0 license](../../LICENSE).
- The Group 05 lockfile selects CesiumJS 1.129.0 (Apache-2.0), Express 5.1.0
  (MIT), and dotenv 16.5.0 (BSD-2-Clause). Optional verification uses
  Playwright 1.66.0 (Apache-2.0).

Aniket Shandilya implemented external source retrieval, testable staging and
track mapping, and exercised the integrated browser and archival paths with
AI-assisted development.

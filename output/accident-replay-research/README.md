# Centennial Airport conflict replay and timing study

In a local copy of the Spring Group 05 Cesium dashboard, the conflict panel first flagged two real aircraft **27 seconds before the reported collision** at Centennial Airport, Colorado. The panel reached its highest band with 12 seconds left. These are results from a one-second replay of FAA reports. No operational warning or pilot response was measured.

This directory contains a **standalone timing experiment**. It shifts N280KL's recorded approach 20 seconds later. The [separate maneuver study](../../bench/group05/README.md#centennial-collision-replay) simulates a turn beginning at the first modeled alert. The normal dashboard launcher does not install either prototype. See the [project report](../../README.md#why-missed-reports-matter) for how this case relates to the radio work.

The most useful story for a demo is the missing warning to **the other pilot**. The Cirrus already had an onboard traffic alert 36 seconds before impact. A controller on a separate frequency did not give the Swearingen pilot an advisory about that Cirrus. The NTSB saw an opportunity for the pilot to recognize the conflict and take action if alerted. It did not establish that the pilot would have succeeded. [NTSB final report, pp. 1–3 and 6–7](https://data.ntsb.gov/carol-repgen/api/Aviation/ReportMain/GenerateNewestReport/103073/pdf)

## Which case fits the research question?

| Case | What investigators established | Evidence and fit |
|---|---|---|
| **Centennial, May 12, 2021** · CEN21FA215 | Actual midair collision. The Cirrus overshoot was the probable cause. Excessive approach speed and a missed controller advisory contributed. All three occupants survived without injury. [NTSB findings](https://www.ntsb.gov/investigations/Pages/CEN21FA215.aspx) | **Use first for two-aircraft ADS-B.** Both FAA CSVs were downloaded, checked and replayed. Both contain 1090ES data. [Docket items 6 and 7](https://web.ntsb.gov/Docket/?ntsbnumber=CEN21FA215) |
| **Washington National, January 29, 2025** · DCA25MA108 | Actual midair collision. The NTSB identified multiple causes, including helicopter route placement, reliance on visual separation, and tower workload and loss of awareness. [NTSB findings](https://www.ntsb.gov/investigations/Pages/DCA25MA108.aspx) | **Best fit if ATC must be causal.** Flight 5342 broadcast ADS-B. PAT25 did not. The ground system still tracked the helicopter. A two-track replay needs mixed sources. [ATC factual report, pp. 13–14](https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=pdf&FileName=00+-+3-A+-+ATC-HP+-+Group+Chairmans+Factual+Report-Rel.pdf&ID=19091984#page=14) |
| **Austin, February 4, 2023** · DCA23FA149 | Runway incursion and near collision. The controller assumed the departing plane would be clear in time. The tower lacked surface detection equipment in dense fog. FedEx went around. [NTSB findings](https://www.ntsb.gov/investigations/Pages/DCA23FA149.aspx) | **Strong controller-error example if an incident qualifies.** [Docket](https://web.ntsb.gov/Docket/?ntsbnumber=DCA23FA149) exhibits [35, Southwest](https://ntsb.box.com/s/a7x5kfxdmk4371yl9gkd1jokcd2emy7u) and [36, FedEx](https://ntsb.box.com/s/ec1d64aix67tb4p5s96cqzdsd94fn4zq) offer ADS-B. Links checked, data untested. The present panel excludes ground traffic. An appropriate detector would compare runway occupancy to approaching traffic, including stopped aircraft. |
| **Moncks Corner, July 7, 2015, and Brown Field, August 16, 2015** | Both were midair accidents with controller errors in the probable cause. One involved an unresolved conflict, the other a misidentified aircraft and a turn into traffic. [NTSB safety report ASR-16/06](https://www.ntsb.gov/investigations/AccidentReports/Reports/ASR1606.pdf) | Strong historical comparisons for radar reconstruction. I did not establish a pair of original ADS-B tracks for either. The [Moncks Corner report, pp. 25–27](https://data.ntsb.gov/carol-repgen/api/Aviation/ReportMain/GenerateNewestReport/91508/pdf#page=25) illustrates how investigators tested hypothetical cockpit traffic alerts. |
| **Überlingen, July 1, 2002** | Late ATC intervention and a crew response contrary to a collision avoidance advisory were central. Maintenance affected the warning systems. [German BFU report, §§1.1 and 3.2](https://aaiu.ie/sites/default/files/BFU%20Germany%20Accident%20B757-200%20AND%20Tupolev%20TU154M%20near%20Uberlingen%20Germany%202002-07-01.pdf#page=112) | Relevant for distinguishing surveillance, ground alerts and cockpit instructions. The available evidence supports a radar and recorder reconstruction. No paired ADS-B files verified. |

None of these findings justifies calling the event a radar hardware failure. A surveillance target, an automated warning, a controller's advisory and the crew's response are four distinct pieces of evidence.

## Reproduce the Centennial replay

Use Node.js 22+ from the repository root. The launcher expects the pinned Group 05 source and its installed dependencies in `core/build/manual-run/group05`. A first [standard dashboard launch](../../bench/group05/README.md#launch) prepares that directory. To use a separate installation, pass the source directory containing `public/` and `node_modules/` as the first argument to the following command.

```sh
node output/accident-replay-research/demo.mjs
```

Open [the local dashboard](http://127.0.0.1:18749/). **Start** rewinds to one minute before impact, **Play** starts the clock, and the slider seeks by whole seconds. Toggle **Simulate N280KL arriving 20 s later** at the same replay time. Stop the server with Ctrl+C. The launcher makes a fresh temporary copy, binds to loopback, uses an offline grid and removes its own stage on normal exit. To change the port set `PORT`.

![Group 05 dashboard showing N280KL and N416DJ at 16:23:30 UTC](dashboard.png)

The starter view is paused at T−22 s. Blue marks the Swearingen on approach to 17L and orange marks the Cirrus turning toward 17R. Their trails end at the reports available at the selected time. The colored connecting line is the existing dashboard's alert. The background is an approximate half-nautical-mile reference grid. The points avoid implying accurate aircraft dimensions or attitudes.

### Walk through the final minute

On May 12, 2021, the Cirrus crossed its assigned extended runway centerline into the neighboring approach. Onboard data showed about 148 knots indicated on base. The flaps-up recommendation was 90–95 knots indicated. ADS-B ground speed alone cannot establish that airspeed comparison. [NTSB final report, pp. 1–3 and 6](https://data.ntsb.gov/carol-repgen/api/Aviation/ReportMain/GenerateNewestReport/103073/pdf)

| Time before reported impact | UTC | What to point out | Evidence |
|---:|---|---|---|
| 36 s | 16:23:16 | Cirrus traffic alert begins and remains active. The Swearingen pilot was on another frequency. | Recorded avionics and ATC findings |
| 27 s | 16:23:25 | Dashboard first shows a potential conflict. The latest fixes are 1.44 NM apart in 3D and differ by 25 ft of pressure altitude. | Browser replay |
| 24 s | 16:23:28 | Panel enters its middle band. | Browser replay |
| 22 s | 16:23:30 | Pause. Current 3D range is 1.12 NM. Straight-line prediction gives a closest approach of 0.18 NM in 18.4 s. The Cirrus keeps turning. | Browser replay and separate calculation |
| 12 s | 16:23:40 | Panel reaches its highest band. The projected closest distance is about 0.12 NM. | Browser replay |
| 0 s | 16:23:52 | Reported collision at 10:23:52 MDT. Stop here. | [NTSB chronology](https://www.ntsb.gov/investigations/Pages/CEN21FA215.aspx) |

The investigators' collision time is a whole-second reference. The last positions were measured 242 and 641 milliseconds before that reference. The markers therefore need not coincide. The demo never moves them to a manufactured impact point. ATC and onboard event annotations come from the investigation. ADS-B alone does not reveal clearances, which pilot heard an advisory or whether that pilot could act.

## Alert timing and approach spacing

**When did the panel flag the encounter?** At T−27 s, nine seconds after the recorded Cirrus cockpit alert. The replay cannot establish how much time a controller or pilot would have needed to recognize the conflict, communicate and respond. The panel does not send alerts to aircraft.

**How does scheduling change the geometry?** We also replayed the Swearingen's same path 20 seconds later, with the Cirrus on the recorded clock. This represents different timing set upstream, before the displayed encounter. The aircraft does not stop, jump or instantly slow in response to the panel. For each comparison, estimate horizontal spacing from both trajectories at the same instant, interpolating between measured position times only for this retrospective calculation.

| Swearingen shifted later | Horizontal spacing one second before the original collision time |
|---:|---:|
| 0 s, recorded timing | 0.030 NM, approximately 55 m |
| 5 s | 0.165 NM |
| 10 s | 0.328 NM |
| 15 s | 0.492 NM |
| 20 s | 0.656 NM, approximately 1,214 m |
| 30 s | 0.985 NM |

Every separation was still decreasing at the end of the comparison window. These figures describe the **same reference instant**. They cannot establish the eventual minimum spacing. Aircraft paths after a hypothetical avoided impact are unknown. The [spacing calculations](spacing.csv) use interpolated simultaneous positions, whereas the live-style display shows the last available asynchronous fixes and 3D range. Their values can differ.

The 20-second scenario gives an important caution. The default panel first flags that pair at T−38 s and briefly reaches its highest band at T−34 s. Its last flag is at T−20 s. A constant-velocity projection can look urgent while one aircraft is turning. This comparison is a sensitivity test. It cannot estimate a false-alarm rate. A credible evaluation needs ordinary parallel approaches, benign turns and independent labeled conflicts before thresholds are selected.

## What was measured

**Source.** The [current public investigation docket](https://web.ntsb.gov/Docket/?ntsbnumber=CEN21FA215) links the FAA exports for [N280KL, exhibit 6](https://ntsb.box.com/s/rspqucienv2rccisgjbyzx0xfu2cojai) and [N416DJ, exhibit 7](https://ntsb.box.com/s/28nt8k8m2tgb27c5vlo5mt54qs21wycp). Exhibit [5, Cirrus onboard data](https://ntsb.box.com/s/jq2mrmpvhbhdiz2f4wjolku9ufeogk15) is a separate reference. Only exhibits 6 and 7 drive this case. The source files include repeated distribution feeds and headers. They are surveillance exports, with no IQ, phase, raw Mode S frames or per-antenna signal levels.

| Aircraft | Address | Rows in full CSV | Distinct selected 1090ES reports | Largest position interval |
|---|---|---:|---:|---:|
| Swearingen N280KL, LYM970 | A2CEE7 | 7,526 | 114 | 1.617 s |
| Cirrus N416DJ | A4EABE | 31,068 | 112 | 1.969 s |

[Extraction code](extract.py) verifies source SHA-256 values and ICAO addresses, treats spreadsheet-like strings as text, and keeps the two-minute interval preceding 16:23:52 UTC. Selection uses `DupMsg=0`, `AirOnGnd=0` and `Valid=3`, then the first report per aircraft, radio link and `PosToa`. The [compact data](centennial.csv) also retains 116 UAT reports for sensitivity testing. Times are signed milliseconds from the reported collision. All observations in this extract were reported before time zero.

**Clock and coordinates.** The replay treats `Time` as an availability proxy. It tracks `PosToa` and `VelToa` separately. No later reports or interpolated positions enter detection. At each whole UTC second the latest eligible 1090ES report per aircraft supplies latitude, longitude, pressure altitude, velocity components interpreted as east and north in knots, and vertical speed in ft/min. Position or velocity older than three seconds is excluded. The median gap from position timestamp to report timestamp is about 0.21 s on each track. This is not a measurement of controller-display latency. Both altitudes use pressure feet. Vertical rate is GNSS-sourced for the Swearingen and barometric for the Cirrus. The sensitivity result below checks that distinction. Heights on the globe are illustrative.

**Native panel.** [The case adapter](centennial.js) temporarily supplies snapshots to the renderer in place of its live connection. The [launcher](demo.mjs) stages the pinned external Group 05 source through [the project's normal preparation code](../../bench/group05/prepare.mjs#L172). It leaves the scoring and existing warning panel intact. The renderer uses constant velocities in Earth-centered coordinates, evaluates [closest approach](../../bench/group05/track-adapter.js#L105) and applies a heuristic score determined by distance and time. In the tested revision the active defaults include a 60 s horizon, 1,000 ft current vertical gate, 500 m and 120 s score scales and a very permissive 2,000 NM distance input. The low, middle and high bands start above scores of 0.2, 0.5 and 0.8. None is a calibrated probability. [Conflict panel](../../bench/group05/conflict-notices.js) · [Project limitations](../../bench/group05/README.md#semantics-and-verification)

**Independent threshold experiment.** [The offline script](study.mjs) calls the same closest-approach helper using a 45 s horizon, current vertical gap at most 200 ft and two consecutive one-second passes. The distance gate is 3D. These are analyst-selected sensitivity settings, unrelated to regulatory minima. Lead is measured on the second qualifying tick. The per-second values are in [timing.csv](timing.csv).

| Projected distance limit | 0.10 NM | 0.20 NM | 0.30 NM | 0.50 NM |
|---|---:|---:|---:|---:|
| Lead in seconds, 1090ES | 9 | 22 | 25 | 32 |
| Including UAT | 9 | 22 | 27 | 33 |
| Extrapolate each last fix to its tick | 9 | 21 | 26 | 33 |
| Suppress both vertical rates | 9 | 22 | 25 | 32 |
| Add 5 s display delay after processing | 4 | 17 | 20 | 27 |
| Shorten horizon to 15 s | 9 | 18 | 21 | 24 |

**Other predictor.** The [gateway model](../../gateway/src/prediction.mjs#L355) is a separate cone-overlap check. With up to 20 s of already available 1090ES history, 0.95 as the cone setting and a 45 s look-ahead, the first overlap starts at T−65 s. At a 15 s horizon it starts at T−31 s. At 300 s the output is intermittent. This is a sensitivity warning about uncertainty growth and discrete prediction steps. It is inappropriate to advertise these times as actionable warnings. The six-second Kalman overlay is also separate from the dashboard conflict score. [All runs](results.txt) · [Forecast documentation](../../bench/group05/README.md#kalman-forecast-comparison)

## A second case where ATC was causal

At Washington National, a ground alert already activated about **26 seconds** before the collision. The tower team did not deliver adequate warnings to both crews. The NTSB concluded that broadcasting the helicopter's position by ADS-B would have made little difference to the timing of that ground alert. Separate NTSB cockpit simulations produced earlier cues under specific equipment assumptions, including about 59 seconds for the airplane and 48 seconds for the helicopter tablet. Those were simulated cues. They are neither measured results from this app nor evidence the crews would have acted. [NTSB ATC presentation, slide 16](https://www.ntsb.gov/investigations/Documents/2_Air%20Traffic%20Control%20Presentation.pdf#page=16) · [NTSB testimony](https://www.ntsb.gov/news/Testimony/Pages/Homendy-20260212.aspx) · [Final report AIR-26-02](https://www.ntsb.gov/investigations/AccidentReports/Reports/AIR2602.pdf)

The [Washington docket](https://web.ntsb.gov/Docket/?ntsbnumber=DCA25MA108) contains usable sources with different evidentiary roles.

- [Exhibit 57, 5342 ADS-B](https://ntsb.box.com/s/sumrn5jtte20s4f843t6506dnzgw3ojv) was downloaded and inspected. Its ZIP contains a KMZ and 32,284 CSV data rows before deduplication. Use January 30 UTC for the January 29 evening collision.
- [Exhibit 58, STARS radar](https://ntsb.box.com/s/vu63cvln7hmldhvzboysmve3sxyqz1vo) is 1.80 GB. A range request for its ZIP directory verified two plot-playback files. The relevant entry is `PCT - PPB - 0145-0230 UTC.ppb`. It requires a PPB reader or export before analysis. The underlying records were not downloaded or decoded. [FAA explanation of PPB](https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=pdf&FileName=Attachment+12+-+FAA+Order+JO+1030_3B+Initial+Event+Response-Rel.pdf&ID=19833527#page=42)
- [Exhibit 238, PAT25 ForeFlight CSV](https://ntsb.box.com/s/px6mlcew4za8e1pmah1sfh3dhoa4g239) was downloaded and checked. This is onboard GPS, unavailable to the tower from this source. The log ends at 20:47:43.7 EST. [NTSB device report, p. 6](https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=pdf&FileName=DCA25MA108+Personal+Electronic+Devices+-+Personal+Computing+Devices+-+Specialist%27s+Factual+Report-Rel.pdf&ID=19493873#page=6)
- [Flight 5342 recorder](https://ntsb.box.com/s/9ok88vd2uoreo2e898rj4cnk9har9tse), [PAT25 recorder](https://ntsb.box.com/s/2t5qkml3i0c4xkqx7a1jl3lca6p69d7g) and [performance study](https://ntsb.box.com/s/ycsgrl5d6mqrvnl38qk00jltukn88fdo) are candidates for reconstruction and validation. Never feed postaccident knowledge into the live-style alert calculation.

**A partial reconstruction worked.** [This calculation](washington.py) aligns the two downloaded sources to 01:47:59 UTC on January 30, using a five-hour offset for the helicopter log. I interpolated horizontal positions within each track, rejected gaps over three seconds and used great-circle distance. At the NTSB's [first ground alert](https://www.ntsb.gov/investigations/AccidentReports/Reports/AIR2602.pdf#page=117), 26 s before the reference, these two sources put the aircraft about 1.46 NM apart horizontally. At the last GPS point, 15.3 s before the reference, the estimate is 0.87 NM. [The data](washington.csv) leave the helicopter position and range blank thereafter. These are approximate retrospective figures, independent of the controller display. I did not combine GPS altitude with pressure altitude or extrapolate through the missing end of the flight. The [NTSB performance study, p. 15](https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=pdf&FileName=DCA25MA108_perfstudy_G-Rel.pdf&ID=19811394#page=15) also identifies an erroneous apparent displacement in third-party multilateration. A public tracking trace needs source checks before use.

To reproduce the Washington calculation, put the original exhibits 57 and 238 in a separate folder as `crj.zip` and `pat25.csv`. Run `python3 output/accident-replay-research/washington.py /path/to/folder` from the project root.

The best demonstration here would switch between an ADS-B-only view, a time-aligned ground-surveillance view and a distinctly labeled investigation reconstruction. Compare alert presentation with the actual 26-second alert and test separating the helicopter route from the conflicting approach as an upstream alternative. Only Centennial was tested in the app. No Washington warning lead time was inferred from these mixed sources.

## Reproduction and next steps

Testing used repository revision `f16dc42`, Node 22 and the local pinned Spring dependency. These research files stand alone from application source. The normal [recording importer](../../bench/iq-gui/map_capture.py#L61) takes radio captures or recorded frames. This prototype bypasses that importer and the gateway, and has no general CSV upload feature. It cannot establish gains from better RF reception, beamforming or an earlier decoder.

From the repository root, the normalized sample is enough for the following commands. The study rewrites `timing.csv` and `spacing.csv` in this directory. The gateway tests open local sockets.

```sh
node output/accident-replay-research/study.mjs
node --test bench/group05/track-adapter.test.mjs gateway/test/prediction.test.mjs
```

To rebuild the sample, save the original two exhibits with names `N280KL.csv` and `N416DJ.csv` in a separate folder and run `python3 output/accident-replay-research/extract.py /path/to/folder`. Original exhibits are excluded from the project. [The browser check](check.cjs) requires a running demo, Chrome and Playwright available to Node. Run `node output/accident-replay-research/check.cjs` to check both modes. The browser test verified two rendered positions on every one-second tick of the final minute in both modes, panel transitions, seeking and playback. All 15 adapter and gateway tests passed.

Before using this approach beyond a classroom demonstration, evaluate independent benign traffic, false alerts per approach, missing reports, timestamp uncertainty and other nearby traffic. A response experiment would also need an independently specified action, time for communication and recognition, aircraft performance constraints, and a trajectory beyond the recorded encounter. The defensible claim here is that a documented warning opportunity can be studied with public surveillance data.

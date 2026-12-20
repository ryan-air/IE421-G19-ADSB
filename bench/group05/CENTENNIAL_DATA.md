# Centennial replay data

[The fixture](centennial-data.json) contains FAA 1090ES surveillance reports from
[NTSB docket CEN21FA215](https://web.ntsb.gov/Docket/?ntsbnumber=CEN21FA215).
The [final report, pp. 1–3 and 6–7](https://data.ntsb.gov/carol-repgen/api/Aviation/ReportMain/GenerateNewestReport/103073/pdf)
places the collision at 10:23:52 MDT on May 12, 2021. That is the whole-second
reference time, 16:23:52 UTC. The same report documents a Cirrus cockpit alert
36 seconds earlier and a missed controller advisory to the Swearingen pilot.
The dashboard calculates its own alerts during replay.

| FAA exhibit | Aircraft | ICAO | Original rows | Retained reports | Vertical rate source |
|---|---|---|---:|---:|---|
| [6](https://ntsb.box.com/s/rspqucienv2rccisgjbyzx0xfu2cojai) | N280KL · Swearingen | A2CEE7 | 7,526 | 114 | GNSS |
| [7](https://ntsb.box.com/s/28nt8k8m2tgb27c5vlo5mt54qs21wycp) | N416DJ · Cirrus | A4EABE | 31,068 | 112 | Barometric |

## Reproducing the selection

1. Parse each CSV as text, stripping the spreadsheet wrapper from strings such
   as `="16:23:10.000"`. Verify `ModeSId` against the aircraft address above.
2. Keep reports with `Time` from 16:21:52 UTC inclusive to 16:23:52 UTC
   exclusive. Require `1090ES=1`, `UAT=0`, `DupMsg=0`, `AirOnGnd=0` and `Valid=3`.
3. Sort each aircraft by `Time`, keeping the first report at each distinct
   `PosToa`. Store `Time`, `PosToa` and `VelToa` as signed milliseconds relative
   to the reference. Preserve the remaining numeric fields in order
   (`LatDeg`, `LonDeg`, `PressAlt`, `Vx`, `Vy`, `Vz`). These give degrees,
   pressure feet, east and north knots, and vertical feet per minute.

The original exhibit SHA-256 digests, in order, are

```text
15a69cf78cae035f6b73ca6ac7cf129f1d5a95f415197c1454ffdc19375d0b01  N280KL.csv
527cc4fbb3ca8fff01aa2b75415cd35b921708d8ddfe782361cd479d1495a758  N416DJ.csv
```

## Reading the replay

Use the latest report available by each replay tick. Report time approximates
availability and cannot establish real controller-display latency. Position
and velocity have separate measurement times. Velocity times occasionally move
backward. The final position fixes precede the reference by 242 ms and 641 ms,
so their markers may remain apart at time zero.

The [timing study](../../output/accident-replay-research/README.md#alert-timing-and-approach-spacing)
compares the recorded approach with a later arrival by N280KL. The maneuver
experiment below keeps the original arrival times and changes the flight
path only after the first modeled alert.

## Hypothetical maneuver

The [simulation](centennial-track.mjs) uses both recorded tracks through the
[dashboard detector](conflict-model.js)'s first alert, T−27 s with default
settings. The model assumes zero response delay. From that instant it uses
only N280KL's state at the alert to generate its subsequent motion. N416DJ
continues on its measured track. The detector reassesses this pair every
second. Without an alert, both scenarios keep the recorded tracks.

The model assumes still air and constant horizontal speed. It approximates
true airspeed with N280KL's groundspeed and computes the coordinated turn
rate in radians per second as `g × tan(bank) / speed`, with speed in m/s.
The [FAA Pilot’s Handbook of Aeronautical Knowledge, p. 5-38](https://www.faa.gov/sites/faa.gov/files/pilots/pilot_handbook.pdf#page=137)
describes this relationship. The following choices are hypothetical.

- N280KL rolls into a left turn over four seconds, reaches 25° of bank and
  rolls out over four seconds. It holds the new course after changing
  direction by 45°. The model integrates the turn at 20 steps per second.
- Starting at the same alert, vertical speed tapers linearly to zero over
  six seconds. The model applies that change to the initial pressure altitude
  and holds the resulting altitude for the rest of the replay.

At the reported collision time, the [default replay](README.md#centennial-collision-replay)
estimates 0.55 NM of 3D separation and a 330 ft altitude difference for this
scenario, compared with 0.02 NM and 25 ft from the final recorded fixes.
The simulation omits pilot and controller reaction times, wind, other traffic
and terrain clearance. It cannot establish what would have happened after
the recording or prove the collision was avoidable. It provides no flight
guidance.

# December 14 camera and radio alignment

The candidate light for **N4174L** stayed within 9.84 pixels of the projected
aircraft position in 95% of 104 sampled frames on the 3840 × 2160 video.
Three other aircraft determined the camera fit. We used the phone's visible
clock for alignment. The host log and the video clock give different offsets.

## Try the pass

Open the [helicopter demo](http://127.0.0.1:8001/?demo=helicopters) on a
[freshly staged Spring dashboard](../group05/README.md#launch). Choose
**N4174L · 173.079 s · Equal-weight reply** to inspect the radio event.
The standard dashboard has no camera controls. Use the [pixel errors](../results/dec14-skyline-errors.csv)
to check the alignment, or [repeat the analysis](#reproduce) with the private video.

In a separate player, open `20261214T192114.916818175_android.mp4`.
The two lights are visible together around video time 160.147 s (IQ 160.720 s).
The recovered reply at IQ 173.07930725 s falls about 172.506 s into the video.
Neither individual Pluto+ channel decoded this N4174L reply. The steered
sum did, and the MATLAB decoder reproduced the payload on that sum.
The frame-average SNR estimates were 24.94 dB on RX1, 32.36 dB on RX2 and
32.79 dB on the beam. The nearest sampled flash was 11 ms earlier on the
estimated timeline. The visual evidence concerns the aircraft trajectory.
A flash supplies no information about the exact transmission or its bits.

Of 20 beam additions on the two helicopter passes, 19 had usable geometry.
The analysis uses the December 14 site. The dashboard’s [`--beam-site` option](../group05/README.md#beamforming-replay)
applies to a separate December 9 recording. Keep site coordinates private.
The antenna phase centers, camera mount offset and height datum are unknown.
The supplied point's component standard deviations describe that point
alone. A surveyed surface and independent echo evidence are still needed
for a field reflection. [RF measurements](DEC14.md#helicopter-replay-results)
· [Receiver and channel methods](TRACK_PASS.md#per-reply-rf-evidence)

## Clock comparison

The matching Android camera files were separate from the three-radio ZIP.
The stream is H.264, 8,570 frames, 287.850 s. We used its presentation
timestamps (PTS) at 90 kHz. The CSV contains one sequential serial per frame
and two host timestamps named `ffmpeg_unix_ns` and `ffplay_unix_ns`. We
interpreted the filename as Chicago local time on December 14, with zero
IQ seconds at 19:21:14.916818175 (01:21:14.916818175 UTC the following day).
The first on-screen second change reads 19:21:16.

The [analysis](skyline.py) thresholds a crop of the changing digits and
takes the midpoint between frames that bracket each second change. Counting
elapsed seconds from the first change accommodates missed digit changes.
Across 284 transitions the offset ranged from 0.5553 to 0.5917 s. The median
gives **IQ seconds ≈ video PTS + 0.57329 s**. The spread includes frame
quantization. Absolute exposure timing, shutter readout and any offset
between the radio start and the filename remain uncertain.

Using the first host timestamp column by serial gives a median offset of
1.36224 s. The difference of 0.789 s matters when a target moves quickly.
Keeping the same camera pose and shifting the RF query by +0.789 s raises
the median N4174L error to 28.21 px. Shifting by −1 s or +1 s gives
38.15 px or 36.34 px. These comparisons test relative timing against the
observed motion. Host processing timestamps do not identify exposure time.

## Camera fit and candidate checks

We visually chose four moving lights and broad search regions on this clip.
Every fourth frame, the script finds the strongest transient above a
temporal median within each region, using 2 × 2 maximum pooling. It masks
bright buildings and the skyline, and requires a luminance increase above
25 on an 8-bit scale. These clip-specific regions include no projected
coordinates. Video positions use full-resolution pixel units.

We interpolated paired-channel ADS-B fixes across gaps up to five seconds.
A TC19 GNSS-minus-barometric height difference within five seconds adjusts
each altitude. The script interpolates differences whose span is at most
five seconds and otherwise uses the nearest eligible value. The original
barometric heights caused substantial vertical errors during exploratory
checks. We used the reported receiver point as a camera position proxy and
converted the aircraft positions into local east, north and up vectors.

A pinhole model with the principal point at image center, square pixels
and zero lens distortion gave heading 218.872° true, pitch −0.277°, roll
−2.554° and focal length 2,633.55 px. The robust least-squares fit used a
soft L1 loss with scale 6 px on each coordinate. The check aircraft had no
weight in that fit.

| Track | Role | Frames with eligible fixes | Median error (px) | p95 error (px) |
|---|---|---:|---:|---:|
| SWA4365 | Fit | 84 | 5.21 | 7.83 |
| SWA1601 | Fit | 223 | 2.33 | 5.17 |
| N145MC | Fit | 43 | 21.86 | 25.75 |
| N4174L | Check | 104 | 5.33 | 9.84 |

For the N4174L light, nine decoded tracks had valid projected positions
inside the frame for at least half of the check observations. We ranked
them by median pixel distance on each track's eligible observations.
The next closest was A70151 at 257.35 px on 95 frames. The candidate
assignment is provisional. This is one retrospectively selected clip,
the height correction was investigated on this session, and multiple
frames follow the same object. Independent visual identities, a surveyed
camera pose and a fresh clip would allow a stronger test.

## Reproduce

To check the two helicopter rows without the video, run this from the
repository root. Each [CSV row](../results/dec14-skyline-errors.csv) gives
the distance in pixels between a light and its projected position in one
eligible frame. The file omits timestamps, image coordinates and site geometry.

```sh
python3 - <<'PY'
import csv
from collections import defaultdict
from statistics import median, quantiles

errors = defaultdict(list)
with open('bench/results/dec14-skyline-errors.csv') as f:
    for row in csv.DictReader(f):
        errors[row['callsign']].append(float(row['error_px']))
for name, values in errors.items():
    p95 = quantiles(values, n=100, method='inclusive')[94]
    print(name, len(values), round(median(values), 2), round(p95, 2))
assert sum(x <= 10 for x in errors['N4174L']) == 100
PY
```

### Repeat the camera fit with private inputs

Use Python 3.11+, NumPy, SciPy and PyAV (tested with PyAV 19.1).
[Prepare the December 14 paired recording](RECORDINGS.md#open-a-large-local-capture-on-the-dashboard)
to produce `beam.json`, `rx1.jsonl` and `rx2.jsonl`. Supply the preparation
output directory as `run`. Keep the following inputs in the private
capture directory under `data/local-recordings`.

- The original Android MP4 with SHA-1 `c74ab3f9eefa92b435aa0134fb21496977003522`.
- Its companion `_android.csv` with SHA-1 `e65f87752e78bcffd8362e2ac793f716e3336a26`.
- The [site JSON](TRACK_PASS.md#survey-input-for-bearings-and-paths) with
  the December 14 RX1 and RX2 hashes in order, site source, `rx1` latitude,
  longitude and height in meters, and `baroToEllipsoidOffsetM` set to zero.
  The skyline analysis uses individual TC19 differences.

```sh
capture=data/local-recordings/20261214T192114.916818175
python3 bench/coherent/skyline.py "$capture" "$run" /tmp/dec14-skyline.json
```

Keep the output JSON private. It contains one
row per paired observation with IQ seconds, observed x and y, then projected
x and y. The rays are keyed by 12 MHz reply tick. The console prints the
timing, pose, competing tracks and residuals for all four passes.

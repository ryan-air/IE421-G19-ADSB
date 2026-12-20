# Optical recognition and Group 05 replay

The detector compares COCO airplane recognition on whole frames and overlapping
640-pixel native crops with Group 24's foreground candidates on the same decoded
frames. It maps all boxes to the input raster, suppresses overlapping boxes
within each method, and uses Group 24's spatial linker for clip-local track IDs.
The motion baseline exports generic candidates with empty class confidence and
box columns. Sparse sampling can fragment every method's track IDs and a single
ID can include unrelated candidates. The linker uses the median sampled frame
interval for gating while exports retain each decoded presentation timestamp.

## Five-minute demo

Stage and run the managed dashboard per the
[Group 05 runbook](../group05/README.md). Open `/?optical=demo`, choose
**Dec 9 · 08:25:43 · original replay**, and select **Replay beamforming pass**.
Pause within the first 18 seconds and choose **View optical camera**. The
synthetic example shows green matched, magenta ambiguous, and orange unmatched
rays. The green ADS-B marker is synthetic too. Seek within the first 18 seconds
to move the rays. Try changing speed or selecting **Hide optics**, then use
**Return to usual feed** to clear the layer. The 5 km ray length is for drawing.
The optical sidecar consumes the managed replay's elapsed clock and recording ID.
The measured RF overlay and helicopter map use their existing paths.

## Run the standalone comparison

Use Python 3.11 in an isolated environment and an authorized Group 24 checkout at
`05e273976fb74e09cdf888ed31d832978df1e726`. The tested model stack used
Transformers 4.57.6, Torch 2.16.0, TorchVision 0.29.2 and timm 1.0.32.
Model files download on the first run and stay in the local model cache.

```sh
python -m pip install 'transformers==4.57.6' torch torchvision timm av opencv-python scipy pandas pyarrow
python bench/optical/detect.py VIDEO observations.csv --group24 /path/to/group24 \
  --duration 20 --stride 3 --review-dir review
```

`--review-dir` writes up to six frames with cyan whole-frame boxes, green tiled
boxes, and orange motion centers. Use `--sky-height` for a known fixed-camera
sky region. Input video PTS is measured relative to the first decoded frame.
For a verified capture-time mapping, add `--utc-anchor FIRST_FRAME_UTC
--time-uncertainty-ms VALUE --timing-source PROVENANCE`. The CSV then contains
Group 24-compatible `t,u,v` fields. Filter to a single method when passing
detections to the upstream verifier.

For the public positive control, download
[John Veit's 14-second Cargolux takeoff clip (CC0)](https://commons.wikimedia.org/wiki/File:Cargolux_747_taking_off_-_Paine_Field_USA_5-19-2012.ogv)
and run the command with `--duration 14 --stride 42`. For the Group 24 preview,
use `out_daytime/dec9_1938s_opposite_exploratory.mp4` and
`--duration 20 --stride 60` in the authorized checkout.

## Validation

| Real input and sampled frames | Full-frame airplane boxes | Tiled airplane boxes |
| --- | ---: | ---: |
| Cargolux takeoff, 9 frames at 1280 × 720 | 10 | 29 |
| Group 24 Dec 9 annotated preview, 10 frames at 1920 × 1080 | 0 | 0 |

Six Cargolux review frames show the obvious aircraft recognized by both modes.
The tiled run frequently reports multiple crops of the fuselage or wing as
separate airplanes. The full-frame run also shows a false positive near the
bottom edge of the first review frame. The takeoff camera moves, so the fixed-camera
foreground counts on that clip describe image change.

Six December 9 review frames show one small dark silhouette in the existing
magnified inset and a much fainter second feature. The airplane model failed
to recognize them at 0.35. Foreground candidates are confounded by baked-in
labels, trails, crop insets, and the skyline. The preview raster and clock
refer to the edited output. Group 24's own candidate CSV uses source pixels
and relative source time. These two samples establish neither recall on raw
sky footage nor nighttime or helicopter coverage. ADS-B was not used as
detection ground truth.

The association adapter was exercised against synthetic Parquet data through
Group 24's real projection and verifier. A single valid candidate, two competing
candidates, and no candidate produced matched, ambiguous and unmatched
observations respectively. Browser validation used the real staged Group 05
dashboard and publisher with the labelled synthetic optical sidecar. The
test exercised pause, seek, 2× resume, hide/show and normal-feed restoration.

## Required data for a real synchronized replay

- An authorized original 15–30 second fixed-camera clip or native pixels
  extracted from it, plus the original frame size and crop/orientation history.
- Capture UTC mapped to first-frame PTS with provenance, uncertainty and any
  clock drift over the interval. Supply the separate replay-zero UTC mapping
  and uncertainty. Record receiver arrival timestamps separately from capture UTC.
- Jinwon Doo's calibration export or another independently verified calibration
  for the same camera, lens and resolution. Supply WGS84 location and ellipsoid
  height, yaw/pitch/roll convention, focal length or horizontal FOV, principal
  point, radial distortion and residuals. Group 24's supported configuration
  assumes centered intrinsics, one focal length and two radial coefficients.
- The corresponding decoded ICAO positions and velocities in Group 24 Parquet,
  the matching Group 05 recording preset, and pressure/altitude reference
  information. RF bearing comparison also requires the independent RF calibration.

The team checkout and documented capture paths exposed RF recordings and two
annotated daytime previews. The source frame timing is described as unconfirmed
in Group 24's status. The supplied Jinwon Box share returned HTTP 404, and a
reusable calibration export was unavailable.

Once the assets are verified, use the Group 24 camera JSON and specify the UTC
and provenance arguments shown by `python bench/optical/sidecar.py --help`.

```sh
python bench/optical/sidecar.py observations.csv camera.json PARQUET_DIR \
  "$STAGE/public/optical-sidecar.json" --group24 "$GROUP24" --recording "$PRESET" \
  --replay-zero-utc "$REPLAY_ZERO_UTC" --replay-uncertainty-ms "$REPLAY_UNCERTAINTY_MS" \
  --timing-source "$REPLAY_TIMING_SOURCE" --calibration-source "$CALIBRATION_SOURCE" \
  --calibration-rms-px "$CALIBRATION_RMS" --qnh "$QNH_HPA" --gate-px "$GATE_PX"
```

Open `/?optical=1` for this sidecar. The exporter preserves Group 24's global
assignment as well as candidates inside the pixel gate. Multiple candidates or
losing a contested assignment remain ambiguous. Pixel residuals compare native
centers with the projected ADS-B positions. Camera origin is WGS84 ECEF metres.
Ray directions are unit vectors in the same Earth-fixed axes. The matched ADS-B
marker comes from the independent ADS-B state. Timing uncertainties and
calibration RMS accompany results as metadata. The gate does not propagate these
uncertainties, and the ray does not provide range.

## Attribution

- **Group 24** supplies `camera/daytime_detect.py` (Rishi, credited by Group 24),
  `camera/daytime_batch.py` and `verify/detect_aircraft.py` (candidate linking),
  and `camera/camera_model.py`, `camera/camera_check.py`, and
  `risk/collision_risk.py` (geometry, prediction, and matching). The available
  history records Sahil Aggarwal at the pinned merge and Group 24's
  Aadyanth Rao and Aryan Patel as authors of the surrounding repository work.
  No top-level license was found. Use a separately authorized checkout.
  [Pinned source](https://github.com/AadyanthRao/IE421_ADSB_DB/tree/05e273976fb74e09cdf888ed31d832978df1e726)
- **Spring 2025 Group 05**, Jonathan Wang, Maison Wu, Bartu Koksal and Kaan
  Yigit, wrote the original dashboard and Cesium tracker. The staging tool
  targets Box archive version `2949181057590`. The archive manifest declares
  ISC and model-asset licensing is unverified.
  [Group 05 source and permissions](../group05/README.md#existing-work-reused)
- **Jinwon Doo** presented the landmark calibration demonstration. Its export
  remains a dependency for that calibration path.
  [University Box share](https://uofi.box.com/s/0ga9riy619pklxth0na8do775hi10kp3)
- **DETR** by Nicolas Carion, Francisco Massa, Gabriel Synnaeve, Nicolas Usunier,
  Alexander Kirillov and Sergey Zagoruyko. The pinned Hugging Face safetensors
  checkpoint declares Apache-2.0. COCO supplies airplane as the target class.
  [Pinned checkpoint](https://huggingface.co/facebook/detr-resnet-50/tree/1d5f47bd3bdd2c4bbfa585418ffe6da5028b4c0b)

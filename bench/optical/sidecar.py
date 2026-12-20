"""Use Group 24 verification and camera rays to export synchronized replay observations."""
import argparse
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("detections")
    parser.add_argument("camera")
    parser.add_argument("parquet_dir")
    parser.add_argument("output", type=Path)
    parser.add_argument("--group24", required=True, type=Path)
    parser.add_argument("--recording", required=True, help="Group 05 replay preset ID")
    parser.add_argument("--replay-zero-utc", required=True, type=datetime.fromisoformat)
    parser.add_argument("--timing-source", required=True, help="Provenance of the replay-to-UTC mapping")
    parser.add_argument("--replay-uncertainty-ms", required=True, type=float)
    parser.add_argument("--calibration-source", required=True)
    parser.add_argument("--calibration-rms-px", required=True, type=float)
    parser.add_argument("--gate-px", required=True, type=float)
    parser.add_argument("--qnh", required=True, type=float)
    parser.add_argument("--method", choices=("full", "tiled", "motion"), default="tiled")
    parser.add_argument("--hold-ms", type=int, default=300)
    a = parser.parse_args()
    if (a.replay_zero_utc.utcoffset() != timedelta(0) or not 0 < a.hold_ms <= 5000
            or not all(math.isfinite(n) for n in (a.gate_px, a.qnh, a.calibration_rms_px, a.replay_uncertainty_ms))
            or min(a.gate_px, a.qnh) <= 0 or min(a.calibration_rms_px, a.replay_uncertainty_ms) < 0):
        parser.error("supply a UTC replay anchor and valid gate, QNH, residual and hold interval")

    sys.path.insert(0, str(a.group24.resolve()))
    from camera.camera_check import Camera, _read_verify_csv, aircraft_states, cmd_verify, project_states
    import numpy as np
    import pandas as pd

    raw = pd.read_csv(a.detections, usecols=["method", "t"], dtype=str)
    selected_times = raw.loc[raw.method == a.method, "t"]
    if not selected_times.str.contains(r"(?:Z|\+00:00)$", na=False).all():
        parser.error("capture timestamps require explicit UTC offsets")
    det = _read_verify_csv(a.detections, ("u", "v"))
    det = det[det.method == a.method].reset_index(drop=True)
    cam = Camera.load(a.camera)
    if (det.empty or not ((det.width_px == cam.width_px) & (det.height_px == cam.height_px)).all()
            or not np.isfinite(det.time_uncertainty_ms).all() or (det.time_uncertainty_ms < 0).any()
            or not ((det.u >= 0) & (det.u < cam.width_px) & (det.v >= 0) & (det.v < cam.height_px)).all()
            or det.timing_source.isna().any() or det.duplicated(["t", "u", "v"]).any()):
        parser.error("require unique UTC detections with camera-sized pixels and timing uncertainty")
    det = det.sort_values("t")
    times = pd.DatetimeIndex(det.t.unique())
    states = aircraft_states(a.parquet_dir, times, a.qnh)
    projected = project_states(cam, states) if len(states) else pd.DataFrame()
    if len(projected):
        forward = cam.enu(projected.lat, projected.lon, projected.h_m) @ cam.rotation()[2]
        projected = projected[forward > 0]
    predictions = {t: group for t, group in projected.groupby("tg")} if len(projected) else {}
    # Group 24's report omits observation IDs and rounds pixels. Rejoin on
    # its reported coordinates and reject collisions instead of guessing.
    def report_key(t, u, v):
        return (t, float(f"{u:.6g}"), float(f"{v:.6g}"))

    with TemporaryDirectory() as directory:
        a.detections = Path(directory) / "detections.csv"
        output = a.output
        a.out = Path(directory) / "verified.csv"
        a.frames, a.min_px = None, 0
        det.to_csv(a.detections, index=False)
        if cmd_verify(a):
            parser.error("Group 24 verification failed")
        verified = pd.read_csv(a.out, dtype={"icao_hex": str})
    matched = {}
    for row in verified[verified.status == "matched"].itertuples():
        matched[report_key(pd.Timestamp(row.t), row.u_det, row.v_det)] = row
    keys = [report_key(row.t, row.u, row.v) for row in det.itertuples()]
    if len(keys) != len(set(keys)):
        parser.error("verification report precision merges nearby observations")

    frames = []
    for stamp, rows in det.groupby("t"):
        elapsed = round((stamp - a.replay_zero_utc).total_seconds() * 1000, 3)
        if elapsed < 0:
            continue
        frame = dict(ms=elapsed, captureUtc=stamp.isoformat(), observations=[])
        candidates = predictions.get(stamp)
        for row in rows.itertuples():
            nearby = []
            if candidates is not None:
                errors = np.hypot(candidates.u - row.u, candidates.v - row.v)
                for state in candidates[(candidates.range_m > 0) & (errors <= a.gate_px)].itertuples():
                    nearby.append(dict(icao=state.icao_hex, lat=state.lat, lon=state.lon, heightM=state.h_m,
                                       adsbAgeS=state.age_s, residualPx=float(errors.loc[state.Index])))
            assignment = matched.get(report_key(stamp, row.u, row.v))
            status = "unmatched"
            if nearby:
                status = "ambiguous"
                if len(nearby) == 1 and assignment is not None and nearby[0]["icao"] == assignment.icao_hex:
                    status = "matched"
            observation = dict(direction=cam.pixel_ray(row.u, row.v).tolist(), status=status,
                               track=row.track_id, label=rows.loc[row.Index, "class"],
                               confidence=None if pd.isna(row.confidence) else row.confidence,
                               u=row.u, v=row.v, timeUncertaintyMs=row.time_uncertainty_ms,
                               captureTimingSource=row.timing_source,
                               candidates=nearby)
            if status == "matched":
                observation["adsb"] = nearby[0]
            frame["observations"].append(observation)
        frames.append(frame)
    if not frames:
        parser.error("no observations at or after replay zero")
    sidecar = dict(version=1, recording=a.recording, synthetic=False, holdMs=a.hold_ms,
                   cameraEcefM=cam.ecef.tolist(), drawLengthM=5000, frames=frames,
                   calibrationRmsPx=a.calibration_rms_px, calibrationSource=a.calibration_source,
                   timingSource=a.timing_source, replayZeroUtc=a.replay_zero_utc.isoformat(),
                   replayUncertaintyMs=a.replay_uncertainty_ms)
    output.write_text(json.dumps(sidecar, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()

"""Reproduce the December 14 skyline timing, visual checks and direct rays."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from analyze_recording import save_report
from fit_pass_array import local_vectors

# Video-only annotations. Times are MP4 PTS seconds. x and y are half-size
# pixel coordinates within the skyline strip starting at full-frame row 380.
# Search broad regions around the four moving lights before using RF tracks.
REGIONS = {
    "AC2859": (0, 18, 10, 380, 230, 300),
    "AC761E": (181, 256, 12, 1000, 210, 350),
    "A0B659": (148, 189, 205, 1410, 0, 250),
    "A4F110": (138, 181, 12, 850, 311, 347),
}
CHECK = "A4F110"
PREFIX = "20261214T192114.916818175"
START_NS = int(datetime(2026, 12, 15, 1, 21, 14, tzinfo=timezone.utc).timestamp()) * 10**9 + 916818175
REPORT = Path(__file__).resolve().parents[1] / "matlab/beamforming/dec14-helicopters.json"


def clock_offset(pts, clock, host_ns):
    """Use the midpoint bracketing each legible second transition on the phone."""
    if len(pts) != len(host_ns) or not np.all(np.diff(pts) > 0):
        raise ValueError("video and host time series disagree")
    changed = np.count_nonzero(clock[1:] != clock[:-1], axis=(1, 2))
    indices = np.flatnonzero(changed > 40) + 1
    if len(indices) < 280:
        raise ValueError("too few readable clock changes")
    midpoint = (pts[indices-1] + pts[indices]) / 2
    # The first change reads 19:21:16, 1.083181825 s after the IQ filename.
    # Round elapsed time to handle digits that change outside the crop.
    elapsed = np.rint(midpoint - midpoint[0])
    offsets = 1.083181825 + elapsed - midpoint
    if np.any(np.diff(elapsed) < 1) or np.ptp(offsets) > .05:
        raise ValueError("clock changes do not follow the one-second cadence")
    host = (host_ns - START_NS) / 1e9 - pts
    print(f"{len(indices)} changes, offset range {offsets.min():.6f} to {offsets.max():.6f} s")
    print("Median host minus PTS relative to IQ start (s)", np.median(host))
    return float(np.median(offsets))


def pick_lights(times, crops, region):
    """Keep one transient peak per sampled frame, ignoring steady skyline lights."""
    _, _, left, _, top, _ = region
    background = np.median(crops[::8], axis=0).astype(np.int16)
    y, x = np.indices(background.shape)
    skyline = (y + top >= 388 - .053 * (x + left)) | (background >= 135)
    labels = []
    for t, frame in zip(times, crops):
        residual = frame.astype(np.int16) - background
        residual[skyline] = 0
        row, col = np.unravel_index(residual.argmax(), residual.shape)
        if residual[row, col] > 25:
            labels.append([t, (left + col) * 2 + .5, (top + row) * 2 + 380.5])
    return np.array(labels, dtype=float)


def observations(pts, clock, crops, host_ns):
    offset = clock_offset(pts, clock, host_ns)
    labels = {}
    for key, region in REGIONS.items():
        start, end = region[:2]
        times = pts[::4]
        times = times[(times >= start) & (times < end)]
        labels[key] = pick_lights(times, crops[key], region)
    return offset, labels


def read_video(folder):
    import av

    video = folder / (PREFIX + "_android.mp4")
    csv = folder / (PREFIX + "_android.csv")
    for path, digest in [(video, "c74ab3f9eefa92b435aa0134fb21496977003522"),
                         (csv, "e65f87752e78bcffd8362e2ac793f716e3336a26")]:
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha1").hexdigest() != digest:
                raise ValueError(f"Unexpected December 14 camera input: {path.name}")
    serial, host_ns, _ = np.loadtxt(csv, delimiter=",", skiprows=1, dtype=np.int64).T
    if not np.array_equal(serial, np.arange(1, 8571)):
        raise ValueError("missing or unordered camera serial numbers")
    times, clock = [], []
    crops = defaultdict(list)
    with av.open(str(video)) as source:
        stream = source.streams.video[0]
        duration = float(stream.duration * stream.time_base)
        stream.codec_context.thread_type = "AUTO"
        for i, frame in enumerate(source.decode(stream)):
            plane = frame.planes[0]
            luma = np.frombuffer(plane, dtype=np.uint8).reshape(-1, plane.line_size)
            times.append(frame.time)
            clock.append(luma[38:86, 180:248] > 145)
            if i % 4:
                continue
            for key, (start, end, left, right, top, bottom) in REGIONS.items():
                if start <= frame.time < end:
                    pixels = luma[380+2*top:380+2*bottom, 2*left:2*right]
                    crops[key].append(pixels.reshape(bottom-top, 2, right-left, 2).max(axis=(1, 3)))
    offset, labels = observations(np.array(times), np.array(clock), crops, host_ns)
    return dict(width=3840, height=2160, fileBytes=video.stat().st_size,
                durationSeconds=round(duration, 6), offsetSeconds=round(offset, 6)), labels


def load_tracks(run, site, report):
    recording = json.loads((run / "beam.json").read_text())
    if recording["inputs"] != report["inputs"] or site["inputs"] != report["inputs"]:
        raise ValueError("site or recording does not match the December 14 paired inputs")
    differences = defaultdict(dict)
    for channel in ("rx1", "rx2"):
        with (run / (channel + ".jsonl")).open() as lines:
            for line in lines:
                row = json.loads(line)
                if row.get("df") == 17 and row.get("tc") == 19 and row.get("gnss_diff") is not None:
                    differences[row["icao"]][round(row["t"], 4)] = row["gnss_diff"]
    return {key: (np.array(track["fixes"]), np.array(sorted(differences[key].items())))
            for key, track in recording["tracks"].items()
            if len(track["fixes"]) >= 2 and differences[key]}


def positions_at(track, seconds):
    fixes, corrections = track
    times = fixes[:, 0]
    index = np.clip(np.searchsorted(times, seconds), 1, len(times)-1)
    exact = (seconds == times[index]) | (seconds == times[index-1])
    valid = ((seconds >= times[0]) & (seconds <= times[-1]) &
             (exact | (times[index] - times[index-1] <= 5)))
    # Use the closest TC19 difference within five seconds. Interpolate only
    # across nearby reports to avoid crossing a long RF gap.
    t, diff = corrections.T
    right = np.clip(np.searchsorted(t, seconds), 0, len(t)-1)
    left = np.maximum(right-1, 0)
    near = np.where(abs(seconds-t[left]) <= abs(seconds-t[right]), left, right)
    valid &= abs(seconds-t[near]) <= 5
    correction = np.where(t[right]-t[left] <= 5, np.interp(seconds, t, diff), diff[near])
    positions = np.column_stack([np.interp(seconds, times, column) for column in fixes[:, 1:].T])
    positions[:, 2] += correction
    return valid, positions


def sightlines(origin, track, seconds):
    valid, positions = positions_at(track, seconds)
    return valid, local_vectors(origin, positions, 0)


def project(params, enu):
    yaw, pitch, roll = np.radians(params[:3])
    east, north, up = enu.T
    across = east*np.cos(yaw) - north*np.sin(yaw)
    forward = east*np.sin(yaw) + north*np.cos(yaw)
    depth = forward*np.cos(pitch) + up*np.sin(pitch)
    down = forward*np.sin(pitch) - up*np.cos(pitch)
    image = np.column_stack((across*np.cos(roll) - down*np.sin(roll),
                             across*np.sin(roll) + down*np.cos(roll)))
    return [1920, 1080] + params[3] * image / np.maximum(depth[:, None], 1)


def camera_fit(origin, tracks, labels, offset):
    rays, pixels = [], []
    for key, points in labels.items():
        if key == CHECK:
            continue
        valid, enu = sightlines(origin, tracks[key], points[:, 0] + offset)
        if valid.sum() < 10:
            raise ValueError(f"too few paired observations for {key}")
        rays.extend(enu[valid])
        pixels.extend(points[valid, 1:])

    def residual(params):
        return (project(params, np.array(rays)) - pixels).ravel()

    fit = least_squares(residual, [215, 0, -3, 2700], loss="soft_l1", f_scale=6)
    if not fit.success or fit.x[3] <= 0:
        raise ValueError("could not fit camera")
    return fit.x


def direct_rays(origin, track, trials):
    ticks = sorted(r["tick"] for w in trials
                   for r in w.get("additions", []) + w.get("weighted", {}).get("added", []))
    valid, positions = positions_at(track, np.array(ticks)/12e6)
    vectors = local_vectors(origin, positions, 0)
    result = []
    for tick, good, enu, altitude in zip(ticks, valid, vectors, positions[:, 2]):
        if good:
            east, north, up = enu
            length = float(np.linalg.norm(enu))
            result.append(dict(tick=tick, altitudeM=round(altitude*.3048, 1),
                               directM=round(length, -1), delayUs=round(length/299.792458, 2),
                               azimuthDeg=round(np.degrees(np.arctan2(east, north)) % 360, 1),
                               elevationDeg=round(np.degrees(np.arcsin(up/length)), 1)))
    return result


def check_association(origin, tracks, points, offset, pose):
    """Rank alternative tracks and test clock shifts with the same frozen camera."""
    seconds = points[:, 0] + offset
    valid, _ = sightlines(origin, tracks[CHECK], seconds)
    targets = points[valid, 1:]
    for shift in (0, -1, 1, .789):
        errors = []
        for key, track in tracks.items():
            ok, enu = sightlines(origin, track, seconds[valid] + shift)
            if ok.sum() < len(targets)/2:
                continue
            predicted = project(pose, enu[ok])
            inside = ((predicted >= [0, 0]) & (predicted < [3840, 2160])).all(axis=1)
            if inside.sum() < len(targets)/2:
                continue
            distance = np.linalg.norm(predicted-targets[ok], axis=1)
            errors.append((round(float(np.median(distance)), 2), key, int(ok.sum())))
        print("Clock shift (s), candidates, best two (median px, ICAO, frames)",
              shift, len(errors), sorted(errors)[:2])


def compare(origin, tracks, labels, offset, report):
    pose = camera_fit(origin, tracks, labels, offset)
    print("Yaw, pitch, roll (deg), focal length (px)", pose.round(3))
    check_association(origin, tracks, labels[CHECK], offset, pose)
    results = {}
    for key, points in labels.items():
        seconds = points[:, 0] + offset
        valid, enu = sightlines(origin, tracks[key], seconds)
        pixels = project(pose, enu[valid])
        error = np.linalg.norm(pixels - points[valid, 1:], axis=1)
        median, p95 = np.percentile(error, [50, 95])
        print(key, len(error), "median, p95 pixels", round(median, 2), round(p95, 2))
        if key in report["tracks"]:
            item = report["tracks"][key]
            samples = np.column_stack((seconds[valid], points[valid, 1:], pixels))
            results[key] = dict(callsign=item["callsign"], samples=samples.round(4).tolist(),
                                medianErrorPx=round(median, 1), p95ErrorPx=round(p95, 1),
                                rays=direct_rays(origin, tracks[key], item["trials"]))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="camera MP4 and CSV, with site.json")
    parser.add_argument("run", type=Path, help="prepared paired recording directory")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = json.loads(REPORT.read_text())
    site = json.loads((args.folder / "site.json").read_text())
    tracks = load_tracks(args.run, site, report)
    meta, labels = read_video(args.folder)
    meta["tracks"] = compare(site["rx1"], tracks, labels, meta["offsetSeconds"], report)
    sources = [REPORT, args.folder / "site.json", args.folder / (PREFIX + "_android.mp4"),
               args.folder / (PREFIX + "_android.csv"), args.run / "beam.json",
               args.run / "rx1.jsonl", args.run / "rx2.jsonl"]
    save_report(args.output, meta, sources)

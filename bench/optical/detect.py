"""Offline semantic observations. Group 24 is loaded from a separate checkout."""
import argparse
import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
from time import perf_counter

MODEL = "facebook/detr-resnet-50"
MODEL_REVISION = "1d5f47bd3bdd2c4bbfa585418ffe6da5028b4c0b"


def starts(size, tile):
    last = max(0, size - tile)
    return sorted(set(range(0, last, max(1, tile * 3 // 4))) | {last})


def overlap(a, b):
    x = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    y = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = x * y
    return intersection / (
        (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    )


def detect(image, infer, tile):
    height, width = image.shape[:2]
    windows = [(0, 0, width, height)]
    if tile:
        windows = [(x, y, min(x + tile, width), min(y + tile, height))
                   for y in starts(height, tile) for x in starts(width, tile)]
    candidates = []
    for x, y, right, bottom in windows:
        for score, (left, top, end_x, end_y) in infer(image[y:bottom, x:right]):
            box = (max(x, x + left), max(y, y + top), min(right, x + end_x), min(bottom, y + end_y))
            if box[0] < box[2] and box[1] < box[3]:
                candidates.append((score, box))
    kept = []
    for score, box in sorted(candidates, reverse=True):
        if all(overlap(box, prior) < 0.45 for _, prior in kept):
            kept.append((score, box))
    return kept


def predictor(threshold, device, revision):
    import torch
    from transformers import DetrForObjectDetection, DetrImageProcessor

    processor = DetrImageProcessor.from_pretrained(MODEL, revision=revision)
    model = DetrForObjectDetection.from_pretrained(
        MODEL, revision=revision, use_safetensors=True
    ).to(device).eval()

    @torch.inference_mode()
    def infer(image):
        batch = processor(images=image, return_tensors="pt").to(device)
        result = processor.post_process_object_detection(
            model(**batch), threshold=threshold, target_sizes=[image.shape[:2]]
        )[0]
        return [(score, box) for score, label, box in zip(
            result["scores"].tolist(), result["labels"].tolist(), result["boxes"].tolist()
        ) if model.config.id2label[label] == "airplane"]

    return infer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video")
    parser.add_argument("output", type=Path)
    parser.add_argument("--group24", required=True, type=Path)
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--duration", type=float, default=20)
    parser.add_argument("--stride", type=int, default=3)
    parser.add_argument("--tile", type=int, default=640, help="Native pixels per tile edge")
    parser.add_argument("--threshold", type=float, default=0.35)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--revision", default=MODEL_REVISION)
    parser.add_argument("--sky-height", type=int, help="Motion detector ROI in native pixels")
    parser.add_argument("--utc-anchor", type=datetime.fromisoformat, help="Verified UTC of the first video frame")
    parser.add_argument("--time-uncertainty-ms", type=float)
    parser.add_argument("--timing-source", help="Provenance for the independently established UTC anchor")
    parser.add_argument("--review-dir", type=Path, help="Save up to six annotated comparison frames")
    a = parser.parse_args()
    if not (0 < a.duration <= 60 and a.start >= 0 and a.stride >= 1 and a.tile >= 32
            and 0 < a.threshold < 1 and (a.sky_height is None or a.sky_height > 0)):
        parser.error("check duration (up to 60 s), start, stride, tile, threshold and sky height")
    if not a.utc_anchor and (a.time_uncertainty_ms is not None or a.timing_source):
        parser.error("timing provenance and uncertainty require a UTC anchor")
    if a.utc_anchor and (a.utc_anchor.utcoffset() != timedelta(0)
                        or a.time_uncertainty_ms is None or not 0 <= a.time_uncertainty_ms < float("inf")
                        or not a.timing_source):
        parser.error("UTC anchoring requires a UTC offset, finite uncertainty and timing source")

    sys.path.insert(0, str(a.group24.resolve()))
    from camera.daytime_batch import spatial_link
    from camera.daytime_detect import candidates, frames
    import cv2
    import numpy as np

    def video_frames():
        return ((pts, frame) for i, (pts, frame) in enumerate(
            frames(a.video, a.start, a.start + a.duration)
        ) if i % a.stride == 0)

    # Bound the median background memory independently of clip frame count.
    background_samples = []
    times = []
    for pts, frame in video_frames():
        if len(background_samples) < 16 and (
            not background_samples or pts - background_samples[-1][0] >= a.duration * 1e9 / 16
        ):
            gray = cv2.cvtColor(frame.to_ndarray(format="rgb24"), cv2.COLOR_RGB2GRAY)
            background_samples.append((pts, gray[:a.sky_height]))
        times.append(pts)
    if not times:
        parser.error("the requested interval contains no decoded frames")
    background = np.median([gray for _, gray in background_samples], axis=0).astype(np.uint8)
    fps = 1e9 / np.median(np.diff(times)) if len(times) > 1 else 1
    infer = predictor(a.threshold, a.device, a.revision)
    methods = ("full", "tiled", "motion")
    observations = {method: [] for method in methods}
    runtimes = dict.fromkeys(methods, 0.0)
    review_indices = set(np.linspace(0, len(times) - 1, min(len(times), 6), dtype=int))
    if a.review_dir:
        a.review_dir.mkdir(parents=True, exist_ok=True)
    for i, (pts, frame) in enumerate(video_frames()):
        image = frame.to_ndarray(format="rgb24")
        h, w = image.shape[:2]
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
        for method in methods:
            started = perf_counter()
            rows = []
            if method == "motion":
                rows.extend((float(u), float(v), None, None) for u, v, _ in
                            candidates(gray, background, background.shape[0]))
            else:
                for score, box in detect(image, infer, a.tile if method == "tiled" else None):
                    rows.append(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, score, box))
            observations[method].append(rows)
            runtimes[method] += perf_counter() - started

        if a.review_dir and i in review_indices:
            annotated = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
            for method, color in zip(methods, [(255, 220, 0), (0, 255, 0), (0, 140, 255)]):
                for u, v, score, box in observations[method][-1]:
                    if box:
                        x1, y1, x2, y2 = map(round, box)
                        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
                        cv2.putText(annotated, f"{method} {score:.2f}", (x1, max(12, y1 - 4)),
                                    cv2.FONT_HERSHEY_SIMPLEX, .45, color, 1)
                    else:
                        cv2.circle(annotated, (round(u), round(v)), 4, color, 1)
            cv2.imwrite(str(a.review_dir / f"{pts / 1e9:.3f}s.jpg"), annotated)

    fields = ["method", "frame", "video_time_s", "t", "u", "v", "x1", "y1", "x2", "y2",
              "class", "confidence", "track_id", "width_px", "height_px", "time_uncertainty_ms", "timing_source"]
    counts = {}
    with a.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for method, rows in observations.items():
            points = [[(u, v, index) for index, (u, v, _, _) in enumerate(frame_rows)]
                      for frame_rows in rows]
            tracks = spatial_link(points, fps, accepted_only=False)
            counts[method] = dict(observations=sum(map(len, rows)), tracks=len(tracks),
                                  seconds=round(runtimes[method], 3))
            for number, track in enumerate(tracks, 1):
                for i, u, v, index in track:
                    _, _, score, box = rows[i][index]
                    seconds = times[i] / 1e9
                    t = (a.utc_anchor + timedelta(seconds=seconds)).isoformat() if a.utc_anchor else ""
                    writer.writerow(dict(method=method, frame=i * a.stride, video_time_s=seconds,
                                         t=t, u=u, v=v, confidence=score, track_id=f"{method}-{number}",
                                         width_px=w, height_px=h, time_uncertainty_ms=a.time_uncertainty_ms,
                                         timing_source=a.timing_source,
                                         **{"class": "airplane" if box else "moving_candidate"},
                                         **dict(zip(fields[6:10], box or ()))))
    print(json.dumps(dict(model=MODEL, revision=a.revision, frames=len(times), width_px=w,
                          height_px=h, timing_source=a.timing_source, methods=counts), indent=2))


if __name__ == "__main__":
    main()

"""Compare the November 30 generator settings with later December 14 RX1/RX2 clips."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from track_pass import RATE, sha

SCRIPTS = Path(__file__).resolve().parents[2] / "core" / "scripts"
SECONDS = 30
BYTES_PER_SECOND = 4 * RATE
ORIGIN = "41.8825,-87.6441"  # Published November 30 generator settings.
CALIBRATED = [
    "--tx-offset-sd", "13.5e3", "--tx-offset-tail", "0.29,33e3,224e3",
    "--pulse-jitter", "0.06,0.06,0.07,0.25",
    "--modes-fruit", "3000,-6,6,0", "--modeac-fruit", "32000,5,13,0",
]


def measure(tools, path, fmt, receiver):
    """Use the same receiver and estimator gates on each isolated 30-second clip."""
    if path.stat().st_size != BYTES_PER_SECOND * SECONDS:
        raise ValueError("incomplete 30-second IQ window")
    calibration = subprocess.check_output([
        sys.executable, SCRIPTS / "iq-calib.py", f"{path}@{fmt}",
        "--seconds", str(SECONDS), "--demod", tools / "adsb-demod", "--jitter", "0", "--json",
    ])
    [stats] = json.loads(calibration)
    del stats["input"]
    stats["sha256"] = sha(path)
    messages = path.with_suffix(".csv")
    subprocess.run([
        tools / "adsb-carrier", path, "--format", fmt, "--rate", str(RATE),
        "--receiver", receiver, "--out", messages, "--quiet",
    ], check=True)
    fits = json.loads(subprocess.check_output([
        sys.executable, SCRIPTS / "carrier-study.py", messages, "--json",
    ]))
    stats["drift_aircraft"] = sum(row["span_s"] >= 20 for row in fits["aircraft"])
    stats["drift_abs_p50_hz_per_s"] = fits["metrics"].get("drift_abs_p50_hz_per_s")
    return stats


def recordings(tools, name, path, work, receiver):
    results = []
    clip = work / f"{name}.sc16"
    for offset in (120, 180, 240):
        with path.open("rb") as stream, clip.open("wb") as out:
            stream.seek(offset * BYTES_PER_SECOND)
            for _ in range(SECONDS):
                out.write(stream.read(BYTES_PER_SECOND))
        stats = measure(tools, clip, "sc16q11", receiver)
        results.append(dict(source=name, offset=offset, **stats))
        print(f"Measured {name} at {offset} s", file=sys.stderr)
    return results


def scenes(tools, work):
    results = []
    clip = work / "scene.cs16"
    for seed in (421, 422, 423):
        for name, flags in (("default", []), ("calibrated", CALIBRATED)):
            subprocess.run([
                tools / "adsb-iqsynth", "--data", clip, "--no-meta", "--threads", "4",
                "--aircraft", "150", "--duration", str(SECONDS), "--seed", str(seed),
                "--format", "cs16", "--rate", str(RATE), "--full-scale", "-63",
                "--receiver", ORIGIN, "--receiver-altitude", "180", "--antenna-height", "10",
                *flags,
            ], check=True, stdout=subprocess.DEVNULL)
            # iqsynth extends a scene to include replies arriving past its end.
            # Give both estimators exactly the same 30 seconds of synthetic IQ.
            if clip.stat().st_size > SECONDS * BYTES_PER_SECOND:
                with clip.open("r+b") as generated:
                    generated.truncate(SECONDS * BYTES_PER_SECOND)
            stats = measure(tools, clip, "cs16", f"{ORIGIN},190")
            results.append(dict(source=name, seed=seed, **stats))
            print(f"Measured {name} seed {seed}", file=sys.stderr)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rx1", type=Path)
    parser.add_argument("rx2", type=Path)
    parser.add_argument("--site", type=Path, required=True, help="capture-bound site JSON for Doppler estimates")
    parser.add_argument("--tools", type=Path, required=True)
    args = parser.parse_args()
    results = {"inputs": [sha(args.rx1), sha(args.rx2)], "siteSha256": sha(args.site), "windows": []}
    if results["inputs"][0] == results["inputs"][1]:
        parser.error("expected distinct RX1 and RX2 recordings")
    site = json.loads(args.site.read_text())
    if site.get("inputs") != results["inputs"]:
        parser.error("site profile must identify these two channels in RX1, RX2 order")
    receiver = ",".join(map(str, site["rx1"]))
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=3) as pool:
        tools = args.tools.resolve()
        jobs = [
            pool.submit(recordings, tools, "rx1", args.rx1, Path(tmp), receiver),
            pool.submit(recordings, tools, "rx2", args.rx2, Path(tmp), receiver),
            pool.submit(scenes, tools, Path(tmp)),
        ]
        for job in jobs:
            results["windows"].extend(job.result())
    print(json.dumps(results, allow_nan=False, indent=2))

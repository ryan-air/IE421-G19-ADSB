"""Prepare large, local IQ recordings for the same RF viewer and dashboard replay as uploads."""
import argparse
from datetime import date
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from recordings import receiver_position

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "coherent"))
from analyze_recording import Channel, analyze, save_report


def prepare(args):
    paths = [p for p in (args.rx1, args.rx2) if p is not None]
    channels = [Channel(p, args.format, args.rate) for p in paths]
    tools = args.tools.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    # Only expose complete runs. Retain each receiver's full independent decode for replay.
    with tempfile.TemporaryDirectory(dir=args.output) as scratch:
        work = Path(scratch)
        run = work / "run"
        run.mkdir()
        report = analyze(channels, tools, work, measure_carrier=True)
        save_report(run / "beam.json", report, paths)
        for i, channel in enumerate(channels):
            stem = f"rx{i+1}"
            beast = work / (stem + ".beast")
            recording = run / ("scenario.adsbrec" if i == 0 else stem + ".adsbrec")
            importer = [tools / "adsb-beast-import", beast, "-o", recording, "--source", "recorded-iq"]
            if len(channel.files) == 2:
                receiver = receiver_position(json.loads(channel.files[0].read_bytes())["global"])
                if receiver:
                    importer += ["--receiver", ",".join(map(str, receiver))]
            subprocess.run(importer, check=True)
            decoded = run / (stem + ".jsonl")
            subprocess.run([tools / "adsb-decode", recording, "-o", decoded], check=True)
            with (run / (stem + "-forecasts.txt")).open("w") as scores:
                subprocess.run(["node", Path(__file__).resolve().parents[2] / "core/bench/score_endpoint_probability.mjs",
                                decoded], stdout=scores, check=True)
            beast.rename(run / beast.name)
        metadata = dict(label=args.label, channels=[p.name for p in paths],
                        captureDay=args.capture_day.isoformat() if args.capture_day else None)
        (run / "prepared.json").write_text(json.dumps(metadata) + "\n")
        dest = args.output / secrets.token_hex(8)
        run.rename(dest)
        print(dest, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rx1", type=Path)
    parser.add_argument("--rx2", type=Path)
    parser.add_argument("--format", help="raw IQ format, e.g. sc16q11 or cu8")
    parser.add_argument("--rate", type=int, help="sample rate for raw IQ")
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="Workbench run directory")
    parser.add_argument("--label", required=True)
    parser.add_argument("--capture-day", type=date.fromisoformat)
    prepare(parser.parse_args())

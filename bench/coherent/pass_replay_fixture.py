"""Export RX1 DF17s for the tracked aircraft with their original Beast timestamps."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from track_pass import frames, write_beast


def export(report, beast, importer, output):
    tracks = json.loads(report.read_text())["tracks"]
    selected = [frame for frame in frames(beast) if frame[1][2:8] in tracks]
    if not selected:
        raise ValueError("No RX1 DF17s for the report's aircraft")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "tracks.beast"
        write_beast(path, selected)
        subprocess.run([importer, path, "-o", output], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("report", "rx1_beast", "importer", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    export(args.report, args.rx1_beast, args.importer, args.output)

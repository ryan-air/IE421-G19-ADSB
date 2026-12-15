"""Prepare scheduled MATLAB cases, then verify their IQ via the Workbench importer."""

import argparse
import json
from pathlib import Path
import time

from server import App, PRESETS, configure, fixture

CASES = {"collisions": ("Scheduled collisions", 6), "horizon": ("Radio horizon", 7)}


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=True)
    if any((folder / f"{stem}.sigmf-{ext}").exists() for stem in CASES for ext in ("meta", "data")):
        raise FileExistsError("Use a fresh folder to generate IQ, or --verify to check the existing recordings.")
    for stem, (name, _) in CASES.items():
        settings = configure(PRESETS[name] | {"generator": "matlab", "schedule": fixture()})
        (folder / f"{stem}.json").write_text(json.dumps({"version": 2, **settings}))


def verify(folder, build):
    # No MATLAB executable is available to App. Only the supplied samples may be decoded.
    app = App(build.resolve(), folder.resolve(), readsb=None)
    for stem, (name, expected) in CASES.items():
        meta = (folder / f"{stem}.sigmf-meta").read_bytes()
        data = folder / f"{stem}.sigmf-data"
        with data.open("rb") as stream:
            run = app.import_recording(meta, stream, data.stat().st_size, {})
        deadline = time.monotonic() + 90
        while True:
            with app.lock:
                state = app.runs[run].copy()
            if state["status"] != "running":
                break
            if time.monotonic() > deadline:
                raise TimeoutError(state["stage"])
            time.sleep(0.1)
        if state["status"] != "ready" or state["notes"]:
            raise RuntimeError(f"{name}: {state['stage']} {state['notes']}")
        score = state["scores"]["C++"]
        print(f"{name}: {score['matched']}/{score['truth']} matched, {score['unmatched']} unmatched")
        if score["truth"] != 9 or score["matched"] < expected or score["unmatched"] != 0:
            raise RuntimeError(f"{name}: expected at least {expected}/9 matches and no unmatched frames")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", type=Path, metavar="BUILD", help="Check rendered recordings with C++")
    args = parser.parse_args()
    if args.verify:
        verify(args.directory, args.verify)
    else:
        prepare(args.directory)

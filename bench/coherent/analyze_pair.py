"""Produce beam, phase transfer and recovery reports for one local SC16Q11 pair.

Run once per timestamped RX1/RX2 pair. Point summarize_batch.py at the
output directory to pool the completed windows.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from analyze_recording import Channel, analyze, save_report
from fit_recording import compare
from summarize_batch import STAMP, capture_time, check_inputs, recovery_counts
from track_pass import RATE, sha

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "bench"))
import recovery_comparison as recovery


def window_stamp(rx1, rx2):
    match = re.fullmatch(rf"{STAMP}_({STAMP})_({STAMP})_rx1\.dat", rx1.name)
    if not match or rx2.name != rx1.name.removesuffix("_rx1.dat") + "_rx2.dat":
        raise ValueError("expected matching SESSION_START_END_rx1.dat and SESSION_START_END_rx2.dat")
    start, end = match.groups()
    if capture_time(start) >= capture_time(end):
        raise ValueError("capture end must follow start")
    if rx1.stat().st_size != rx2.stat().st_size:
        raise ValueError("expected equal channel lengths")
    return start


def phase_report(training, beam, site):
    # Use the verified reference geometry as a hypothesis for the other recording.
    geometry = dict(rx1=site["rx1"], baroToEllipsoidOffsetM=site["baroToEllipsoidOffsetM"])
    try:
        return compare(training, beam, geometry, site["spacingM"], None)
    except ValueError as error:
        if "held-out aircraft" not in str(error) and "multiple training" not in str(error):
            raise
        return dict(trainingInputs=training["inputs"], validationInputs=beam["inputs"],
                    nominalSpacingM=site["spacingM"], unscored=str(error))


def recovery_report(paths, beam, tools, work):
    binaries = {name: sha(tools / name) for name in ("adsb-demod", "adsb-sic")}
    samples = beam["samples"][0]
    result = dict(start_s=0, duration_s=samples / RATE, sample_count=samples,
                  sample_rate_hz=RATE, format="sc16q11", files=[p.name for p in paths],
                  sha256=beam["inputs"], tool_sha256=binaries,
                  recovery_script_sha256=sha(Path(recovery.__file__)))
    rx1, rx2 = [recovery.decode(tools, work, [p, "--format", "sc16q11", "--rate", str(RATE)])
                for p in paths]
    result["rx1"] = recovery.field_scores(rx1, rx2["clean"])
    result["rx2"] = recovery.field_scores(rx2, rx1["clean"])
    for channel in ("rx1", "rx2"):
        recovery_counts(result[channel]["results"])
    return result


def publish(work, reports, targets):
    # Stage all three before making any visible. link() refuses to replace
    # another run's output, even if that run finished while we decoded.
    for kind, data in reports.items():
        targets[kind].parent.mkdir(mode=0o700, exist_ok=True)
        save_report(work / kind, data, [])
    linked = []
    try:
        for kind, path in targets.items():
            os.link(work / kind, path)
            linked.append(kind)
    except OSError:
        for kind in linked:
            if targets[kind].samefile(work / kind):
                targets[kind].unlink()
        raise


def run(rx1, rx2, tools, reference, site, output, recovery_tools=None):
    stamp = window_stamp(rx1, rx2)
    targets = {kind: output / kind / f"{stamp}.json" for kind in ("beam", "phase", "recovery")}
    for target in targets.values():
        if target.exists():
            raise FileExistsError(f"report already exists: {target}")
    paths = [rx1, rx2]
    sources = [*paths, reference, site]
    before = [p.stat() for p in sources]
    training = json.loads(reference.read_text())
    survey = json.loads(site.read_text())
    if training["inputs"] != survey["inputs"]:
        raise ValueError("site must identify the ordered reference channels")
    if training["decoderSha256"] != sha(tools / "adsb-demod"):
        raise ValueError("rebuild the reference with the same beam decoder")
    channels = [Channel(p, "sc16q11", RATE) for p in paths]
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as directory:
        work = Path(directory)
        beam = analyze(channels, tools, work)
        phase = phase_report(training, beam, survey)
        phase.update(siteSha256=sha(site), trainingReportSha256=sha(reference),
                     assumption="Common receiver site and approximate antenna spacing across captures")
        scores = recovery_report(paths, beam, recovery_tools or tools, work)
        for path, previous in zip(sources, before):
            current = path.stat()
            if (not os.path.samestat(previous, current) or previous.st_size != current.st_size
                    or previous.st_mtime_ns != current.st_mtime_ns):
                raise ValueError(f"input changed during analysis: {path.name}")
        check_inputs(stamp, beam, scores, phase)
        publish(work, dict(beam=beam, phase=phase, recovery=scores), targets)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rx1", type=Path)
    parser.add_argument("rx2", type=Path)
    parser.add_argument("--tools", type=Path, required=True, help="directory containing the receiver tools")
    parser.add_argument("--recovery-tools", type=Path, help="separate adsb-demod and adsb-sic build")
    parser.add_argument("--reference", type=Path, required=True, help="December 14 paired analyze_recording.py JSON")
    parser.add_argument("--site", type=Path, required=True, help="reference-bound site JSON including spacingM")
    parser.add_argument("--output", type=Path, required=True, help="directory for the three report subdirectories")
    try:
        run(**vars(parser.parse_args()))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))

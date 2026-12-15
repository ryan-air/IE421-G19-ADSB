#!/usr/bin/env python3
"""Score individual and magnitude-diversity decodes against shared DF17 events."""

import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
CORE_SCRIPTS = ROOT / "core" / "scripts"
SPEC = importlib.util.spec_from_file_location("iq_score", CORE_SCRIPTS / "iq-score.py")
IQ_SCORE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(IQ_SCORE)


def run(command):
    process = subprocess.run(command,capture_output=True,text=True)
    if process.returncode:
        raise RuntimeError(process.stderr.strip() or f"{command[0]} exited {process.returncode}")


def truth_for(path, samples, rate):
    meta = json.loads(path.read_text())
    info = meta["global"]
    if info["core:sample_rate"] != rate or info["core:datatype"] != "cf32_le":
        raise ValueError("expected common-rate cf32_le channels")
    if path.with_suffix(".sigmf-data").stat().st_size != samples*8:
        raise ValueError(f"{path.name}: sample count differs from manifest")
    rows = {a["adsb:event_id"]: a for a in meta["annotations"]}
    if len(rows) != len(meta["annotations"]):
        raise ValueError("event IDs must be unique within each channel")
    return rows


def score(metadata, path, rate):
    decoded = [row for row in IQ_SCORE.parse_beast(path.read_bytes())
               if len(row[1])==28 and int(row[1][:2],16)>>3==17]
    false, _ = IQ_SCORE.score_by_time(list(metadata.values()), decoded, 12e6/rate, offset=0)
    return {key for key, row in metadata.items() if row["_hit"]}, len(false)


def evaluate(folder, decoder):
    manifest = json.loads((folder/"manifest.json").read_text())
    if manifest["version"] != 1 or len(manifest["recordings"]) != 2:
        raise ValueError("expected a version 1 paired recording")
    samples, rate = manifest["samples"], manifest["sample_rate_hz"]
    if rate <= 0 or rate != int(rate):
        raise ValueError("magnitude baseline needs an integer sample rate")
    rate = int(rate)
    a, b = [truth_for(folder/f"rx{i}.sigmf-meta",samples,rate) for i in (1,2)]
    if a.keys() != b.keys() or any((a[k]["adsb:hex"],a[k]["adsb:tx_ns"])
                                  != (b[k]["adsb:hex"],b[k]["adsb:tx_ns"]) for k in a):
        raise ValueError("RX1 and RX2 disagree on the shared transmission plan")
    maximum_skew = max((abs(a[k]["adsb:sample_pos"]-b[k]["adsb:sample_pos"]) for k in a),default=0)
    if maximum_skew > 0.5:
        raise ValueError("magnitude baseline needs sub-sample aligned channels")

    with tempfile.TemporaryDirectory(prefix="adsb-pair-score-") as work:
        out = Path(work)
        combined = out/"energy"
        run([sys.executable,str(CORE_SCRIPTS/"iq-diversity.py"),"combine",
             str(folder/"rx1.sigmf-data"),str(folder/"rx2.sigmf-data"),
             "--format","cf32","--rate",str(rate),"--method","energy","-o",str(combined)])
        channels = [folder/"rx1.sigmf-meta",folder/"rx2.sigmf-meta",combined.with_suffix(".sigmf-meta")]
        results = []
        for i,(meta,truth) in enumerate(zip(channels,(a,b,a))):
            beast = out/f"decoder-{i}.beast"
            run([str(decoder),str(meta),"--weak-bits","0","--beast",str(beast)])
            results.append(score(truth,beast,rate))

    (first, first_false), (second, second_false), (energy, energy_false) = results
    union = first | second
    collided = {k for k in a if a[k]["adsb:collided"] or b[k]["adsb:collided"]}

    def report(events, unmatched):
        return {"matched":len(events),"matched_collided":len(events & collided),
                "unmatched_decodes":unmatched,"event_ids":sorted(events)}

    return {
        "fixture": manifest["source"].get("fixture"),
        "total": len(a),
        "collided": len(collided),
        "maximum_channel_skew_samples": maximum_skew,
        "rx1": report(first,first_false),
        "rx2": report(second,second_false),
        "union": report(union,None),
        "energy": report(energy,energy_false),
        "energy_additions": sorted(energy-union),
        "energy_baseline_losses": sorted(union-energy),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pair", type=Path)
    parser.add_argument("--decoder", type=Path, default=ROOT/"core/build/release/tools/adsb-demod")
    args = parser.parse_args()
    try:
        print(json.dumps(evaluate(args.pair,args.decoder),indent=2))
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"scoreAdsbCorridorPair: {error}\n")


if __name__ == "__main__":
    main()

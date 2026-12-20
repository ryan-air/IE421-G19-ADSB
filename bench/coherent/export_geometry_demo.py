"""Export only the confirmed Dec 14 geometry replies for the helicopter demo."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile

from recover_geometry import CLOCK, RATIOS, REFERENCE, group_candidates
from track_pass import run, write_beast

EXPECTED = {"A4F110": 9, "A0B659": 33}
OUTPUT = REFERENCE.with_name("dec14-geometry.json")
RF = REFERENCE.with_name("dec14-helicopters-rf.jsonl")


def export(report, reference):
    original = json.loads(reference)
    if (report["referenceSha256"] != hashlib.sha256(reference).hexdigest()
            or report["inputs"] != original["inputs"]
            or report["decoderSha256"] != original["decoderSha256"]):
        raise ValueError("recovery does not match the original helicopter pass")

    # Regroup retimed candidates across all weights and both phase signs before
    # applying the single-channel veto. A payload can recur at distinct times.
    groups = group_candidates(report["candidates"])
    if groups != report["groups"]:
        raise ValueError("candidate groups disagree with the recovery report")
    tracks = {key: [] for key in EXPECTED}
    for group in groups:
        weights = [name for name in RATIOS if name in group["confirmedLanes"]]
        if group["single"] or not weights:
            continue
        tick, payload = group["tick"], group["payload"]
        key = payload[2:8]
        if (key not in tracks or not re.fullmatch(r"8[89A-F][0-9A-F]{26}", payload)
                or type(tick) is not int or type(group["rtl"]) is not bool
                or type(group["magnitude"]) is not bool):
            raise ValueError("invalid helicopter DF17 event")
        if tracks[key] and tick <= tracks[key][-1]["tick"]:
            raise ValueError("expected distinct increasing ticks per helicopter")
        if not any(w["status"] == "insufficient phase calibration"
                   and w["start"]*CLOCK <= tick < w["end"]*CLOCK
                   for w in original["tracks"][key]["trials"]):
            raise ValueError("reply outside a skipped helicopter window")
        tracks[key].append(dict(tick=tick, payload=payload, weights=weights,
                                rtl=group["rtl"], alsoMagnitude=group["magnitude"]))
    if {key: len(rows) for key, rows in tracks.items()} != EXPECTED:
        raise ValueError("unexpected number of confirmed helicopter replies")
    return dict(inputs=original["inputs"], tracks=tracks)


def add_positions(result, tools):
    """Decode the recovered position reports alongside the receiver frames for global CPR."""
    header, *events = map(json.loads, RF.read_text().splitlines())
    if (header["reportSha256"] != hashlib.sha256(REFERENCE.read_bytes()).hexdigest()
            or header["inputs"] != result["inputs"] or header["clockHz"] != CLOCK):
        raise ValueError("receiver frames do not match the helicopter pass")
    frames = [(e["tick"], e["payload"], 255) for e in events if e["source"].startswith("RX")]
    replies = {(e["tick"], e["payload"]): e for rows in result["tracks"].values() for e in rows}
    frames.extend((t, p, 255) for t, p in replies)
    frames.sort()
    with tempfile.TemporaryDirectory() as folder:
        beast, rec, decoded = (Path(folder) / ("demo." + ext) for ext in ("beast", "adsbrec", "jsonl"))
        write_beast(beast, frames)
        run(tools / "adsb-beast-import", beast, "-o", rec)
        run(tools / "adsb-decode", rec, "-o", decoded)
        rows = map(json.loads, decoded.read_text().splitlines())
        for (tick, payload, _), row in zip(frames, rows, strict=True):
            if row["hex"] != payload or abs(row["t"] - tick/CLOCK) > 1e-6:
                raise ValueError("decoded frames out of sync")
            reply = replies.get((tick, payload))
            if reply is not None and row.get("pos"):
                lat, lon, method = row["pos"]
                if row["st"] != "ok" or row.get("ground") or method != "global":
                    raise ValueError("expected a global airborne position")
                reply["position"] = [lat, lon, row["alt"]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="private recover_geometry.py JSON")
    parser.add_argument("--tools", type=Path, required=True, help="directory with adsb-beast-import and adsb-decode")
    args = parser.parse_args()
    result = export(json.loads(args.report.read_text()), REFERENCE.read_bytes())
    add_positions(result, args.tools)
    OUTPUT.write_text(json.dumps(result, indent=2) + "\n")

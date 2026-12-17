"""Fit a common antenna baseline and test it on unseen aircraft, optionally in another recording."""
import argparse
from bisect import bisect_left
import json
import math
from pathlib import Path

from analyze_recording import save_report
from fit_pass_array import study
from track_pass import sha


def pilots(report):
    if report.get("schema") != "adsb-recording-rf-v1" or len(report["inputs"]) != 2:
        raise ValueError("expected a paired analyze_recording report")
    observations = []
    for key, track in report["tracks"].items():
        fixes = track["fixes"]
        times = [p[0] for p in fixes]
        for e in track["events"]:
            phase = e["rx2MinusRx1Deg"]
            if (e["decodedChannels"] != [1,2] or phase is None or
                    any(v is None or v < 10 for v in e["channelSnrDb"])):
                continue
            t = e["tick"] / report["clockHz"]
            i = bisect_left(times,t)
            if i < len(times) and times[i] == t:
                pos = fixes[i][1:]
            elif i == 0 or i == len(times) or times[i] - times[i-1] > 5:
                continue
            else:
                f = (t-times[i-1]) / (times[i]-times[i-1])
                pos = [a+f*(b-a) for a,b in zip(fixes[i-1][1:], fixes[i][1:])]
            observations.append((key, pos, phase))
    return observations


def compare(training, validation, site, spacing, target):
    if not 0 < spacing <= 10:
        raise ValueError("expected a nominal spacing in (0, 10] m")
    if (len(site["rx1"]) != 3 or not all(math.isfinite(v) for v in site["rx1"]) or
            abs(site["rx1"][0]) > 90 or abs(site["rx1"][1]) > 180 or
            not math.isfinite(site["baroToEllipsoidOffsetM"])):
        raise ValueError("invalid site coordinates or altitude correction")
    reports = [training] if validation is None else [training, validation]
    if "inputs" in site and any(r["inputs"] != site["inputs"] for r in reports):
        raise ValueError("recording differs from the capture-bound site file; supply the common installation profile")
    if validation is not None and set(training["inputs"]).intersection(validation["inputs"]):
        raise ValueError("validation reuses a training IQ channel")
    names = {key: t["callsign"] for r in reports for key,t in r["tracks"].items()}
    held = None if validation is None else pilots(validation)
    result = study(pilots(training), names, site, target, spacing, held, include_quarter=False)
    result.update(trainingInputs=training["inputs"], nominalSpacingM=spacing,
                  validationInputs=validation["inputs"] if validation is not None else None)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("training","site","output"):
        p.add_argument(name,type=Path)
    p.add_argument("--spacing-m",type=float,required=True)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--validation",type=Path)
    group.add_argument("--holdout",type=str.upper)
    a = p.parse_args()
    try:
        train, site = [json.loads(f.read_text()) for f in (a.training,a.site)]
        validation = json.loads(a.validation.read_text()) if a.validation else None
        report = compare(train, validation, site, a.spacing_m, a.holdout)
        report["siteSha256"] = sha(a.site)
        save_report(a.output, report, [f for f in (a.site, a.training, a.validation) if f])
    except ValueError as error:
        p.error(str(error))

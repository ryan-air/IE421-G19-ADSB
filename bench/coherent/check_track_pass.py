"""Cross-check candidate bursts from track_pass.py with the independent MATLAB receiver."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from track_phase import phase_radians
from track_pass import RATE, complex_samples, coherent, frames, indexed, near, noise_power, sha, trial_beast


def matlab_string(path):
    return "'" + str(path).replace("'", "''") + "'"


def check(rx1, rx2, report, matlab, demod, receiver_dir, work):
    if [sha(rx1), sha(rx2)] != report["inputs"]:
        raise ValueError("IQ hashes differ from the experiment")
    raw = [np.memmap(path, dtype="<i2", mode="r").reshape(-1,2) for path in (rx1,rx2)]
    # Each actual burst is placed inside a 4096-sample slice with observed noise
    # and traffic on both sides. MATLAB receives IQ alone, without the event list.
    if sha(demod) != report["decoderSha256"]:
        raise ValueError("C++ decoder differs from experiment")
    keys, delay = [], report["rx2DelaySamples"]
    controls = {}
    for track in report["tracks"].values():
        for row in track["trials"]:
            if not row.get("additions") or row["start"] in controls:
                continue
            start = row["start"]
            begin = start*RATE - RATE//50
            stop = row["end"]*RATE + RATE//50
            streams = []
            for ch, offset in zip(raw, (0,delay)):
                noise = noise_power(complex_samples(ch,(start-1)*RATE,start*RATE)[::8])
                samples = complex_samples(ch,begin+offset,stop+offset)
                streams.extend(trial_beast(demod,work,.01*samples/np.sqrt(noise),begin*5))
            controls[start] = indexed(streams)

    names = ("beam", "rx1", "rx2")
    meta = {"global":{"core:datatype":"cf32_le","core:sample_rate":RATE,"core:num_channels":1},
            "captures":[{"core:sample_start":0}],"annotations":[]}
    with ExitStack() as stack:
        files = [stack.enter_context((work/(name+".sigmf-data")).open("wb")) for name in names]
        for track in report["tracks"].values():
            for row in track["trials"]:
                if not row.get("additions"):
                    continue
                start = row["start"]
                noise = [noise_power(complex_samples(ch,(start-1)*RATE,start*RATE)[::8]) for ch in raw]
                for event in row["additions"]:
                    event["windowedSingle"] = near(controls[start], (event["tick"],event["payload"],0), 2400)
                    base = event["tick"]//5 - 1024
                    phase = phase_radians(row, np.arange(base, base+4096))
                    a = complex_samples(raw[0],base,base+4096)
                    b = complex_samples(raw[1],base+delay,base+delay+4096)
                    for samples, output in zip((.01*coherent(a,b,*noise,phase),a,b), files):
                        samples.astype("<c8").tofile(output)
                    keys.append((event, len(keys)*4096*5 + event["tick"]-base*5))
    if keys:
        jobs = []
        for name in names:
            src, out = work/(name+".sigmf-meta"), work/(name+".beast")
            src.write_text(json.dumps(meta))
            jobs.append(f"decodeSigmf({matlab_string(src)},{matlab_string(out)},"
                        "preambleStudyReceiver('soft',true,0.75,'sequence',true,false))")
        subprocess.run([matlab,"-batch",";".join([f"addpath({matlab_string(receiver_dir)})",*jobs])],check=True)
        for name in names:
            lookup = indexed(frames(work/(name+".beast")))
            for event, tick in keys:
                event.setdefault("matlab",{})[name] = near(lookup,(tick,event["payload"],0))
    report["crosscheck"] = "MATLAB preambleStudyReceiver, sequence, no repair; 4096-sample candidate excerpts, exact DF17 and ±20 Beast ticks"


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("rx1","rx2","report","output","matlab","demod"):
        p.add_argument(name,type=Path)
    p.add_argument("--receiver-dir", type=Path, default=Path(__file__).resolve().parents[1]/"matlab")
    args = p.parse_args()
    result = json.loads(args.report.read_text())
    with tempfile.TemporaryDirectory() as tmp:
        check(args.rx1,args.rx2,result,args.matlab,args.demod.resolve(),args.receiver_dir.resolve(),Path(tmp))
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")

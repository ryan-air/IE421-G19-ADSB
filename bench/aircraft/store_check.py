"""Verify two existing stores against the CLI with private temporary recordings."""
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys


def compare(executable, tools, path):
    reference = subprocess.check_output([tools/'adsb-replay',path,'--hash-only'],text=True).strip()
    output = subprocess.check_output([executable,path],text=True)
    runs = [json.loads(line) for line in output.splitlines()]
    if [r['pair'] for r in runs]!=list(range(4)) or any(r['hash']!=reference for r in runs):
        raise ValueError('incomplete measurement or reference mismatch')
    return dict(runs=runs,median_ns={key:median(r[key+'_seconds']*1e9/r['records'] for r in runs)
                                    for key in ('flat','naive')})


def measure(executable,tools,path):
    if path.suffix=='.adsbrec':
        return compare(executable,tools,path)
    if path.suffix!='.beast' or path.stem[-1] not in '12':
        raise ValueError('expected ADSBREC or numbered Beast stream')
    with os.fdopen(os.memfd_create('recording'),'w+b') as f:
        rec = f'/proc/{os.getpid()}/fd/{f.fileno()}'
        subprocess.run([tools/'adsb-beast-import',path,'-o',rec,'--receiver',os.environ['RECEIVER'],
                        '--receiver-id',path.stem[-1]],check=True,stdout=sys.stderr)
        return compare(executable,tools,rec)


if __name__=='__main__':
    for path in map(Path,sys.argv[3:]):
        print(json.dumps(measure(sys.argv[1],Path(sys.argv[2]),path)),flush=True)

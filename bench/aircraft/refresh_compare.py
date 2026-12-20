"""Compare position changes and refreshes without altering either feed."""
from collections import Counter
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys

from feed import events


def collect(rows):
    changed,refresh,quality = Counter(),Counter(),Counter()
    n = 0
    for r in rows:
        mask = r.get('update_mask',0)
        n += 1
        if mask & 4097:
            if mask & 4097 == 4097:
                raise ValueError('both change and refresh')
            key = (r['icao'],r['event_ts_ns'],r['lat_e7'],r['lon_e7'])
            (changed if mask&1 else refresh)[key] += 1
            if mask&1:
                quality[key+(r['nic'],r['nac_p'],r['sil'],r['nuc_p'])] += 1
    return n,changed,refresh,quality


@contextmanager
def replay_feed(tools,path,rx):
    fds = [os.memfd_create(s) for s in ('input','output')]
    src,dst = [f'/proc/{os.getpid()}/fd/{fd}' for fd in fds]
    try:
        for cmd in ([tools/'adsb-beast-import',path,'-o',src,'--receiver-id',rx,
                     '--receiver',os.environ['RECEIVER']],
                    [tools/'adsb-replay',src,'--out',dst,'--hash-only']):
            subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
        yield dst
    finally:
        for fd in fds:
            os.close(fd)


def replay(tools,path,rx):
    with replay_feed(tools,path,rx) as dst:
        return collect(events(dst,True))


def compare(a,b):
    return dict(events=[a[0],b[0]],changes=[a[1].total(),b[1].total()],
                common=(a[1]&b[1]).total(),common_quality=(a[3]&b[3]).total(),
                refresh=[a[2].total(),b[2].total()])


if __name__=='__main__':
    old,new,*paths = sys.argv[1:]
    for p in paths:
        print(json.dumps(compare(*(replay(Path(t),p,Path(p).stem[-1]) for t in (old,new)))),
              flush=True)

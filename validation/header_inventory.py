"""Read-only DF17 header hypothesis screen. No corrected frames leave this tool."""
from collections import Counter
import json
from pathlib import Path
import sys

from pyModeS.util import crc

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'core/scripts'))
from adsbrec import Recording


def scan(records):
    prior = {}
    counts = Counter()
    formats = Counter()
    kinds = Counter()
    addresses = set()
    latest = -1
    for row in records:
        if row.rx_ns < latest:
            raise ValueError('reversed clock')
        latest = row.rx_ns
        counts['records'] += 1
        m = row.payload
        if len(m)!=14 or row.flags:
            continue
        df = m[0]>>3
        addr = int.from_bytes(m[1:4],'big')
        if df==17:
            if not crc(m.hex()):
                prior[addr] = latest
            continue
        if (df^17).bit_count()!=1:
            continue
        formats[df] += 1
        candidate = bytes([136|(m[0]&7)])+m[1:]
        if crc(candidate.hex()):
            continue
        kinds[m[4]>>3] += 1
        addresses.add(addr)
        counts['candidate'] += 1
        for name,key in [('direct',addr),('original_syndrome',crc(m.hex()))]:
            if key in prior and latest-prior[key]<=60_000_000_000:
                counts[name] += 1
    return dict(counts=counts, screened_df=formats, candidate_tc=kinds, addresses=len(addresses))


if __name__=='__main__':
    for name in sys.argv[1:]:
        print(json.dumps(scan(Recording.open(name))),flush=True)

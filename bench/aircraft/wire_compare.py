"""Compare independent stream validators on length-prefixed v1 records."""
from collections import Counter
import gzip
import json
from pathlib import Path
import struct
import sys
from time import perf_counter

from feed import events, wire


def inspect(path, direct):
    counts = Counter()
    active = {}
    start = perf_counter()
    with open(path,'rb') as probe:
        compressed = probe.read(2)==b'\x1f\x8b'
    with (gzip.open if compressed else open)(path,'rb') as src:
        while prefix := src.read(2):
            n = int.from_bytes(prefix,'little')
            raw = src.read(n)
            if len(prefix)!=2 or len(raw)!=n or (n,raw[:2]) not in ((72,b'U\x01'),(16,b'D\x01')):
                raise ValueError('framing')
            counts['records'] += 1
            if direct:
                key, stamp = struct.unpack_from('<IQ',raw,4)
            else:
                u = (wire.decode_track_update if n==72 else wire.decode_track_delete)(raw)
                key, stamp = u['icao'],u['event_ts_ns']
            if n==16:
                if (raw[3] if direct else u['reserved']):
                    counts['reserved'] += 1
                if key in active and active[key]>stamp:
                    counts['backward'] += 1
                if active.pop(key,None) is None:
                    counts['orphan_delete'] += 1
                continue
            if direct:
                mask = int.from_bytes(raw[2:4],'little')
                lat,lon = struct.unpack_from('<ii',raw,24)
                nic,flags,nac,sil,res = raw[53],raw[54],raw[68],raw[69],raw[71]
            else:
                mask,lat,lon = u['update_mask'],u['lat_e7'],u['lon_e7']
                nic,flags,nac,sil,res = (u[k] for k in ('nic','flags','nac_p','sil','reserved'))
            if direct:
                heading,speed = struct.unpack_from('<HH',raw,64)
                version,nuc = raw[55],raw[70]
            else:
                heading,speed = u['heading_cdeg'],u['airspeed_kt']
                version,nuc = u['adsb_version'],u['nuc_p']
            if (36000<=heading<65535 or (flags&16 and heading==65535)
                    or (flags&32 and speed==65535)
                    or (flags&64 and (flags&48 or 65535 in (heading,speed)))):
                counts['air_data'] += 1
            if res or flags & 128 or mask & 0x7000:
                counts['reserved'] += 1
            if 4 <= sil <= 7:
                counts["per_sample_sil"] += 1
            if nac>11 or nic>11 or sil>7 or nuc>9 or 7<version<255:
                counts['integrity'] += 1
            if mask&1 and (abs(lat)>900000000 or abs(lon)>1800000000):
                counts['coordinate'] += 1
            if key in active and active[key]>stamp:
                counts['backward'] += 1
            active[key]=stamp
    if not counts:
        raise ValueError("empty feed")
    return dict(counts),perf_counter()-start


if __name__=='__main__':
    path = Path(sys.argv[1])
    start = perf_counter()
    n = sum(1 for _ in events(path,True))
    print(json.dumps(dict(roundtrip=[n,perf_counter()-start],schema=inspect(path,False),
                          direct=inspect(path,True)),indent=2))

"""Split the supplied paired export, retaining exact shared ticks."""
import collections, hashlib, io, json, re, sys, zipfile
from pathlib import Path

LIMITS = [(0,28750000000),(31250000000,43750000000),(46250000000,61502610560)]
FRAME = re.compile(rb'\x1a(?:2(?:[^\x1a]|\x1a\x1a){14}|3(?:[^\x1a]|\x1a\x1a){21})')


def frames(data):
    i = 0
    while i<len(data):
        m = FRAME.match(data,i)
        if not m:
            raise ValueError(f'invalid Beast frame at {i}')
        raw = data[i+2:m.end()].replace(b'\x1a\x1a',b'\x1a')
        yield int.from_bytes(raw[:6],'big'),data[i+1],raw[6:]
        i = m.end()


def encode(t,typ,body):
    return bytes((26,typ))+(t.to_bytes(6,'big')+body).replace(b'\x1a',b'\x1a\x1a')


def split(path,out):
    z = zipfile.ZipFile(path)
    summary = {}
    for rx in ('rx1','rx2'):
        last = -1
        for part in json.loads(z.read('MANIFEST.json')):
            if 'stream_sha256' not in part:
                continue
            data = zipfile.ZipFile(io.BytesIO(z.read(part['package']))).read(rx+'.beast')
            if hashlib.sha256(data).hexdigest()!=part['stream_sha256'][rx]:
                raise ValueError('stream digest')
            counts = collections.Counter()
            buffers = [bytearray() for _ in LIMITS]
            for t,typ,b in frames(data):
                if t<last or t>=LIMITS[-1][1]:
                    raise ValueError('clock')
                last = t
                counts[b[1]>>3]+=1
                for j,(start,end) in enumerate(LIMITS):
                    if start<=t<end:
                        buffers[j].extend(encode(t-start,typ,b))
                        break
            if counts.total()!=part['counts'][rx]:
                raise ValueError('count')
            summary[part['package']+rx] = counts
            for j,data in enumerate(buffers):
                if data:
                    with (out/f'{j}{rx}.beast').open('xb') as dst:
                        dst.write(data)
    return summary


if __name__=='__main__':
    print(json.dumps(split(*map(Path,sys.argv[1:])),indent=2))

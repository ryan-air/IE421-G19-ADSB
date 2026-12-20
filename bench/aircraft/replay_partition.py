"""Linux memory-backed replay with fresh state on every partition."""
import gzip
import os
from pathlib import Path
import subprocess
import sys

def run(prefix, tools, evidence, receiver):
    a = Path(__file__).resolve().parent
    src = prefix+'.beast'
    def call(cmd,output=None,stdin=None):
        with open(prefix+'.log','ab') as log:
            if output is None:
                subprocess.run(cmd,check=True,stderr=log,stdout=log)
            else:
                with open(prefix+output,'xb') as dst:
                    with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=log,stdin=stdin) as proc:
                        with gzip.GzipFile(fileobj=dst,mode='wb',compresslevel=1) as g:
                            for chunk in iter(lambda:proc.stdout.read(65536),b''):
                                g.write(chunk)
                        if proc.wait():
                            raise RuntimeError(cmd[0])
    handles = [os.memfd_create(name) for name in ('input','feed')]
    rec,feed = [f'/proc/{os.getpid()}/fd/{fd}' for fd in handles]
    try:
        call([tools/'adsb-beast-import',src,'-o',rec,'--receiver',receiver,'--receiver-id',prefix[-1]])
        call([tools/'adsb-replay',rec,'--out',feed,'--hash-only'])
        call([sys.executable,'-B',a/'research_tracks.py',feed,'0',prefix+'-count.json'],'-tracks.gz')
        call([sys.executable,'-B',a/'precision.py',feed],'-precision.gz')
        with open(src,'rb') as f:
            call([evidence,'--full'],'-ev.gz',f)
        for flag,name in [('--tangent','rows'),('--dense','dense')]:
            call(['node',a/'outage.mjs',prefix+'-tracks.gz',prefix+'-ev.gz','0',flag],'-'+name+'.gz')
    finally:
        for fd in handles:
            os.close(fd)

if __name__=='__main__':
    run(sys.argv[1],Path(sys.argv[2]),sys.argv[3],os.environ['RECEIVER'])

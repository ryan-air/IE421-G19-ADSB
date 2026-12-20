"""Post-score sensitivity only. No refitting on December."""
import json
from pathlib import Path
import sys
import numpy as np
from session_transfer import read
from score_outage import contrast


def view(rows,seen):
    targets = [r for r in rows if '60' in r['gaps']]
    data = {}
    for name,subset in [('all',targets),('new', [r for r in targets if r['icao'] not in seen])]+[
        (g,[r for r in targets if r['group']==g]) for g in sorted({r['group'] for r in targets})]:
        if not subset:
            continue
        values = np.asarray([r['gaps']['60'] for r in subset])
        addr = [r['icao'] for r in subset]
        data[name] = dict(n=len(addr),mean_speed_proxy_mps=float(values[:,0].mean()/60),
                          raw_coverage=float(np.mean(values[:,2]<=values[:,4])),
                          gateway_m=float(values[:,2].mean()),turn_m=float(values[:,3].mean()),
                          delta=contrast(values[:,3]-values[:,2],addr))
    return data


if __name__=='__main__':
    folder = Path(sys.argv[1])
    seen = {r['icao'] for p in sys.argv[2:] for r in read(p)}
    results = []
    for j in range(3):
        pair = [list(read(folder/f'{j}rx{i}-rows.gz')) for i in (1,2)]
        results.append([view(rows,seen) for rows in pair])
        seen.update(r['icao'] for rows in pair for r in rows)
    print(json.dumps(results,indent=2,allow_nan=False))

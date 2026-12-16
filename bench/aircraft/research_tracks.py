"""Stream v1 events into terminal segments for the five-day Chicago study."""
import json
import math
import sys

from feed import events
from parked import offset
from departure import survey

DAY = 86400*10**9
AIRPORTS = {'ORD': (41.9742,-87.9073), 'MDW': (41.7868,-87.7522)}


def tracks(rows, origin, counts):
    active = {}

    def finish(key):
        samples = active.pop(key, [])
        if not samples or samples[-1][0]-samples[0][0] < 90*10**9:
            return
        start, end = samples[0][0], samples[-1][0]+1000
        near, far = sorted((samples[0],samples[-1]), key=lambda s:s[3])
        distance, airport = min((math.hypot(*offset(a,near[1:3])),name)
                                for name,a in AIRPORTS.items())
        if distance > 8000 or near[3]>=3000 or far[3]-near[3]<1000:
            return
        counts['candidates'] += 1
        if start < origin or end > origin+5*DAY:
            return
        phase = 'climb' if near is samples[0] else 'descent'
        points = [dict(timestamp=t/1e6,lat=x,lon=y,altitude=z,nac=q) for t,x,y,z,q in samples]
        yield dict(icao=f'{key:06X}',id=f'{key:06X}-{start}',start=start/1e6,end=end/1e6,
                   group=airport+'-'+phase,points=points)

    for u in rows:
        key = u['icao']
        if 'update_mask' not in u or u['flags'] & 14 or u['update_mask'] & 32768:
            yield from finish(key)
        if not u.get('update_mask',0)&1 or u['flags']&14 or u['alt_ft']==-2**31:
            continue
        t = u['event_ts_ns']
        if key in active:
            dt = t-active[key][-1][0]
            if dt==0:
                counts['duplicate_times'] += 1
                continue
            if not 0 < dt <= 120*10**9:
                yield from finish(key)
        active.setdefault(key,[]).append((t,u['lat_e7']/1e7,u['lon_e7']/1e7,u['alt_ft'],u['nac_p']))
    for key in list(active):
        yield from finish(key)


if __name__=='__main__':
    path, start, output = sys.argv[1:]
    counts = dict(candidates=0,duplicate_times=0)
    data = sorted(tracks(events(path),int(start),counts),key=lambda f:f['start'])
    if not data:
        raise SystemExit('no matching terminal segments')
    counts['departures'] = survey(data)
    with open(output,'w') as dst:
        json.dump(counts,dst,indent=2)
    for f in data:
        print(json.dumps(f,separators=(',',':')))

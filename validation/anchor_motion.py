"""Retrospective short-baseline consistency against the next global airborne fix."""
from collections import defaultdict
from decimal import Decimal
import json
import math
from pathlib import Path
import sys

from transition_context import isolated_changes

SECOND = 10**9


def motion(start,end,velocities):
    t,lat,lon = start
    stop,y,x = end
    if stop<=t:
        raise ValueError('nonpositive interval')
    north = math.radians(y-lat)*6371000
    east = math.radians((x-lon+180)%360-180)*6371000*math.cos(math.radians((lat+y)/2))
    dt = (stop-t)/SECOND
    distance = math.hypot(north,east)
    result = dict(seconds=dt, distance_m=distance, chord_kt=distance/dt*3600/1852)
    points = [(s,g,h) for s,g,h in velocities if t-3*SECOND<=s<stop]
    if not points or points[0][0]>t:
        return result
    for i,(s,g,h) in enumerate(points):
        until = points[i+1][0] if i+1<len(points) else stop
        if until<=s or not (0<=g and 0<=h<=360):
            raise ValueError('invalid velocity sequence')
        if until<=t:
            continue
        if until-s>3*SECOND:
            return result
        length = g*1852/3600*(until-max(t,s))/SECOND
        north -= length*math.cos(math.radians(h))
        east -= length*math.sin(math.radians(h))
    result['residual_m'] = math.hypot(north,east)
    return result


def audit(folder, lines):
    isolated = isolated_changes(folder)
    pending, velocity = defaultdict(list),defaultdict(list)
    comparisons = []
    censored = 0
    received = 0
    for line in lines:
        received += 1
        r = json.loads(line,parse_float=Decimal)
        if r.get('df')!=17:
            continue
        addr,t = r['icao'].upper(),int(r['t']*SECOND)
        tc = r.get('tc',0)
        if tc==19 and r.get('sub') in (1,2) and 'gs' in r and 'trk' in r:
            velocity[addr].append((t,float(r['gs']),float(r['trk'])))
        if 'pos' not in r:
            continue
        lat,lon,source = r['pos']
        point = (t,float(lat),float(lon))
        if 5<=tc<=8:
            censored += len(pending.pop(addr,[]))
        elif source=='global':
            for p in pending.pop(addr,[]):
                if t-p[0]<=30*SECOND:
                    comparisons.append(motion(p,point,velocity[addr]))
                else:
                    censored += 1
        elif (9<=tc<=18 and source=='local' and
              (addr,t,round(lat*10**7),round(lon*10**7)) in isolated):
            pending[addr].append(point)
    censored += sum(map(len,pending.values()))
    if received != json.loads((folder/"feed.json").read_text())["sent"]:
        raise ValueError("incomplete decoder stream")
    return dict(comparisons=comparisons,censored=censored)


if __name__ == '__main__':
    print(json.dumps(audit(Path(sys.argv[1]),sys.stdin),allow_nan=False,indent=2))

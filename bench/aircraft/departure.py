"""Descriptive comparisons with FAA d-TPP 2611 charts, not ATC clearances."""
from collections import Counter
import json
import math
import sys

# NASR NAV_BASE.csv GCO DME coordinates and elevation (feet).
GCO = (41.99408888, -87.90232777, 646)


def range_nm(p):
    lat, lon, elevation = GCO
    north = (p['lat']-lat)*111195
    east = (p['lon']-lon)*111195*math.cos(math.radians(lat))
    return math.hypot(north,east,(p['altitude']-elevation)*.3048)/1852


def crossing(points, distance):
    for a,b in zip(points,points[1:]):
        if not 0 < b['timestamp']-a['timestamp'] <= 15000:
            continue
        start,end = range_nm(a),range_nm(b)
        if start < distance <= end:
            f = (distance-start)/(end-start)
            return a['altitude']+f*(b['altitude']-a['altitude'])
    return None


def plateau(points):
    # Two or more reports near the chart altitude spanning at least 15 seconds.
    start = previous = None
    for p in points:
        if p['altitude']>3500:
            break
        t = p['timestamp']
        if abs(p['altitude']-3000)>100:
            start = None
        elif start is None or not 0 < t-previous <= 5000:
            start = t
        elif t-start >= 15000:
            return True
        previous = t
    return False


def survey(rows):
    counts = Counter()
    for f in rows:
        p = f['points']
        if f['group']=='ORD-climb':
            counts['ORD'] += 1
            for nm, minimum in [(5.5,3000),(8.5,4000)]:
                altitude = crossing(p,nm)
                if altitude is not None:
                    counts[f'{nm}_observed'] += 1
                    counts[f'{nm}_at_or_above'] += int(altitude >= minimum)
        if f['group']=='MDW-climb':
            counts['MDW'] += 1
            counts['MDW_plateau'] += int(plateau(p))
    return counts


if __name__=='__main__':
    with open(sys.argv[1]) as src:
        print(json.dumps(survey(map(json.loads,src)),indent=2))

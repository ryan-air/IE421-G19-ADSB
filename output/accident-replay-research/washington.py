"""Retrospective horizontal comparison only. Never pass these mixed sources to the alert test."""
import csv
import datetime as dt
import hashlib
import io
import math
from pathlib import Path
import sys
import zipfile

here=Path(__file__).resolve().parent
folder=Path(sys.argv[1])
for name,expected in [('crj.zip','b142a63a6c9efb46177988bf4bc713816580ee99f28f1e1fbc01430e9ce68b55'),
                      ('pat25.csv','e006eb28f8e79c19b109181d75abcb918e735f4f49b9086ee23774c40ae4ec50')]:
    if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=expected:
        raise ValueError('Expected original NTSB exhibit in '+name)

def rel(t):
    return round((dt.datetime.strptime(t,'%H:%M:%S.%f')-dt.datetime(1900,1,1,1,47,59)).total_seconds(),3)

with zipfile.ZipFile(folder/'crj.zip') as z:
    source=io.TextIOWrapper(z.open('ADS-B - JIA5342 - N709PS.csv'))
    rows=list(csv.DictReader(source))
    print(len(rows),'FAA rows')
    crj=sorted((rel(d['PosToa'][2:-1]),float(d['LatDeg']),float(d['LonDeg'])) for d in rows
               if '="01/30/2025 01:46:50'<=d['Time']<'="01/30/2025 01:47:59'
               and d['DupMsg']=='0' and d['1090ES']=='1' and d['Valid']=='3'
               and d['AirOnGnd']=='0' and d['ModeSId']=='="A97753"')
with (folder/'pat25.csv').open(newline='') as f:
    # The Jan 29 EST log crosses to Jan 30 UTC (+5 hours).
    gps=[(rel('01'+t[2:]),float(lat),float(lon))
         for t,lon,lat,*_ in list(csv.reader(f))[9:] if '20:46:50'<=t<'20:47:59']
print('last relative GPS time',gps[-1][0])
for track in (crj,gps):
    assert all(a[0]<b[0] for a,b in zip(track,track[1:]))
    print(len(track),'positions. Largest gap in seconds',round(max(b[0]-a[0] for a,b in zip(track,track[1:])),3))

def sample(track,t):
    for (start,lat,lon),(end,y,x) in zip(track,track[1:]):
        if start<=t<=end and end-start<=3:
            f=(t-start)/(end-start)
            return (lat+(y-lat)*f,lon+(x-lon)*f)
    return None

def distance(a,b):
    # Great-circle approximation on a mean Earth sphere.
    lat,lon=map(math.radians,a)
    y,x=map(math.radians,b)
    q=math.sin((y-lat)/2)**2+math.cos(lat)*math.cos(y)*math.sin((x-lon)/2)**2
    return round(2*6371008.8*math.asin(math.sqrt(q))/1852,4)

with (here/'washington.csv').open('w',newline='') as f:
    dest=csv.writer(f,lineterminator='\n')
    dest.writerow('seconds_from_reference,jet_adsb_lat,jet_adsb_lon,pat25_tablet_lat,pat25_tablet_lon,horizontal_nm'.split(','))
    for t in sorted([*range(-60,0),gps[-1][0]]):
        a,b=sample(crj,t),sample(gps,t)
        assert a is not None
        dest.writerow([t,*[f'{v:.7f}' for v in a],*([f'{v:.7f}' for v in b]+[distance(a,b)] if b else ['','',''])])

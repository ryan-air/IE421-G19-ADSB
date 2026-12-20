"""Extract a compact sample from NTSB CEN21FA215, exhibits 6/7. Python 3, no downloads."""
import csv
import datetime as dt
import hashlib
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
T0 = dt.datetime(2021, 5, 12, 16, 23, 52)
SOURCES = [
    ("N280KL", "A2CEE7", "15a69cf78cae035f6b73ca6ac7cf129f1d5a95f415197c1454ffdc19375d0b01"),
    ("N416DJ", "A4EABE", "527cc4fbb3ca8fff01aa2b75415cd35b921708d8ddfe782361cd479d1495a758"),
]

def offset(text):
    # FAA CSV wraps strings like ="16:23:10.000". Parse as plain text.
    clock = text.removeprefix('="').removesuffix('"')
    if '/' not in clock:
        clock = '05/12/2021 ' + clock
    return round((dt.datetime.strptime(clock, "%m/%d/%Y %H:%M:%S.%f") - T0).total_seconds()*1000)

def extract(folder):
    records = []
    for registration, hex_id, digest in SOURCES:
        src = folder / (registration + '.csv')
        if hashlib.sha256(src.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Expected original NTSB bytes in {src}")
        seen = set()
        with src.open(newline='', encoding='utf-8-sig') as fp:
            rows = list(csv.DictReader(fp))
        print(registration, len(rows), 'source rows')
        for row in sorted(rows, key=lambda r: r['Time']):
            if not ('="05/12/2021 16:21:52' <= row['Time'] < '="05/12/2021 16:23:52'):
                continue
            if row['DupMsg'] != '0' or row['AirOnGnd'] != '0' or row['Valid'] != '3':
                continue
            assert row['ModeSId'] == f'="{hex_id}"'
            link = {'10':'1090ES', '01':'UAT'}[row['1090ES'] + row['UAT']]
            available, pos, vel = (offset(row[k]) for k in ('Time', 'PosToa', 'VelToa'))
            assert max(pos,vel) <= available < 0
            if (link,pos) in seen:
                continue
            seen.add((link,pos))
            records.append([available, pos, vel, registration, hex_id, link,
                            row['LatDeg'],row['LonDeg'],row['PressAlt'],
                            *[float(row[k]) for k in ('Vx','Vy','Vz')], row['VVSrc']])
    with (HERE/'centennial.csv').open('w', newline='') as fp:
        writer=csv.writer(fp, lineterminator='\n')
        writer.writerow('report_ms pos_ms vel_ms reg hex link lat lon pressure_ft east_kt north_kt vertical_fpm vertical_source'.split())
        writer.writerows(sorted(records))

if __name__ == '__main__':
    extract(Path(sys.argv[1]))

"""Extract Chicago main bodies using FAA Layout_Data/Stardp_rf.txt."""
import hashlib
import itertools
import json
import sys
import zipfile

SHA = '538c8219a9c88ca35c31d3f7162870effab0a2d6c8c1ca833ef155ebf3a314be'


def degrees(value):
    return int(value[:-5]) + int(value[-5:-3])/60 + int(value[-3:])/36000


def catalog(records):
    result = {a: {'arrivals': {}, 'departures': []} for a in ('ORD', 'MDW')}
    for key, group in itertools.groupby(records, lambda line: line[:5]):
        rows = list(group)
        airports = {r[30:35].strip() for r in rows if r[10:12] == 'AA'}
        for airport in airports.intersection(result):
            if key.startswith('D'):
                result[airport]['departures'].append(rows[0][51:81].strip())
                continue
            code = rows[0][38:51].strip()
            paths = result[airport]['arrivals'].setdefault(code, [])
            path = []
            for row in rows:
                if row[10:12] == 'AA':
                    if row[30:35].strip() == airport and path and path not in paths:
                        paths.append(path)
                    continue
                if row[38:51].strip():
                    if row[38:51].strip() != code:
                        break  # enroute transitions are separate
                    path = []
                if row[13] != 'N' or row[21] != 'W':
                    raise ValueError('unexpected Chicago fix')
                path.append([row[30:35].strip(), degrees(row[14:21]), -degrees(row[22:30])])
    return result


if __name__ == '__main__':
    with open(sys.argv[1], 'rb') as src:
        digest = hashlib.sha256()
        for chunk in iter(lambda: src.read(1048576), b''):
            digest.update(chunk)
        if digest.hexdigest() != SHA:
            raise SystemExit('Expected FAA 29 October 2026 NASR release')
    with zipfile.ZipFile(sys.argv[1]) as archive:
        with archive.open('STARDP.txt') as lines:
            print(json.dumps(catalog(line.decode('latin1') for line in lines)))

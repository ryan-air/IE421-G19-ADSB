"""Extract date-pinned FAA runway ends and published procedure bodies."""
import csv
import hashlib
import io
import json
import sys
from zipfile import ZipFile

from nasr import SHA, catalog


def geometry(path):
    with open(path,'rb') as src:
        if hashlib.file_digest(src,'sha256').hexdigest() != SHA:
            raise ValueError('expected 29 October 2026 NASR')
    with ZipFile(path) as archive:
        with archive.open('STARDP.txt') as lines:
            result = catalog(line.decode('latin1') for line in lines)
        with ZipFile(io.BytesIO(archive.read('CSV_Data/29_Oct_2026_CSV.zip'))) as nested:
            with nested.open('APT_RWY_END.csv') as data:
                for r in csv.DictReader(io.TextIOWrapper(data,encoding='latin1')):
                    if r['ARPT_ID'] not in result:
                        continue
                    if not all(r[k] for k in ('LAT_DECIMAL','LONG_DECIMAL','TRUE_ALIGNMENT')):
                        result[r['ARPT_ID']].setdefault('omitted',[]).append(r['RWY_END_ID'])
                        continue
                    result[r['ARPT_ID']].setdefault('ends',[]).append([
                        r['RWY_END_ID'],float(r['LAT_DECIMAL']),float(r['LONG_DECIMAL']),
                        float(r['TRUE_ALIGNMENT'])])
    return result


if __name__ == '__main__':
    print(json.dumps(geometry(sys.argv[1])))

"""Audit physical Q-bit heights, raw frame provenance and readsb's SBS coverage."""
import argparse
import collections
import json
from decimal import Decimal
from pathlib import Path
import statistics
import sys
import zlib

from feed import events
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'legacy'))
from compare_positions import Recording, crc24_syndrome, load_sbs_positions
from compare_fields import repaired_hex


def control(recording, target):
    # Synthetic causal control only. Never use this recording for the gate.
    source = Recording.open(recording)
    if source.source != 'synthetic':
        raise ValueError('control requires adsb-synth')
    raw = bytearray(recording.read_bytes())
    offset = 64
    changed = 0
    for record in source:
        p = record.payload
        offset += 19+source.version
        if len(p) == 14 and p[0] >> 3 == 17 and 20 <= p[4] >> 3 <= 22 and not crc24_syndrome(p):
            frame = bytearray(p)
            frame[4] -= 11 << 3  # substitute 9,10,11 while retaining CPR/altitude
            frame[-3:] = bytes(3)
            frame[-3:] = crc24_syndrome(frame).to_bytes(3, 'big')
            if crc24_syndrome(frame):
                raise ValueError('invalid new parity')
            raw[offset:offset+14] = frame
            changed += 1
        offset += len(p)
    if not changed or offset != len(raw)-24:
        raise ValueError('missing control inputs')
    raw[offset+16:offset+20] = zlib.crc32(raw[64:offset]).to_bytes(4, 'little')
    with target.open('xb') as out:
        out.write(raw)
    return changed


def audit(directory, alternate=None):
    counts = collections.Counter()
    fixes = {}
    reference = {}
    residuals = {'feet': [], 'metres': []}
    with (directory/'frames.jsonl').open() as frames:
        for line in frames:
            d = json.loads(line, parse_float=Decimal)
            if d['st'] not in ('ok', 'fixed') or d['df'] not in (17, 18):
                continue
            addr, t = d['icao'], int(d['t']*10**9)
            if d['df']==17 and 'alt' in d and not d.get('gnss'):
                reference[addr,'baro'] = t, d['alt']
            if d['df']==17 and 'gnss_diff' in d:
                reference[addr,'diff'] = t, d['gnss_diff']
            if d.get('tc') not in (20,21,22):
                continue
            payload = d['hex']
            if 'fixed_bit' in d:
                payload = repaired_hex(payload, d['fixed_bit'])
            bits = f'{int(payload,16):0112b}'
            tc = int(bits[32:37],2)
            if tc != d['tc'] or crc24_syndrome(bytes.fromhex(payload)):
                raise ValueError('frame provenance failed')
            fixes[addr,t] = tc
            counts['frames'] += 1
            ac = bits[40:52]
            if ac[7] != '1':
                counts['non_q'] += 1
                continue
            feet = 25*int(ac[:7]+ac[8:], 2)-1000
            if feet != d.get('alt') or not d.get('gnss'):
                raise ValueError('Q-bit altitude mismatch')
            counts['q_matches'] += 1
            a, b = reference.get((addr,'baro')), reference.get((addr,'diff'))
            if d['df']==17 and a and b and 0 <= t-a[0] <= 10**10 and 0 <= t-b[0] <= 10**10:
                estimate = a[1]+b[1]
                residuals['feet'].append(abs(feet-estimate))
                residuals['metres'].append(abs(int(ac,2)/0.3048-estimate))
    meta = json.loads((directory/'feed.json').read_text())
    sbs = load_sbs_positions(directory/'sbs.csv', meta)
    alt_meta = json.loads((alternate/'feed.json').read_text()) if alternate else None
    other = load_sbs_positions(alternate/'sbs.csv', alt_meta) if alternate else {}
    available = {key:rows.copy() for key, rows in other.items()}
    addresses = set()
    for u in events(directory/'new.bin'):
        if not u.get('update_mask',0) & 1:
            continue
        addr = f"{u['icao']:06X}"
        tc = fixes.get((addr,u['event_ts_ns']))
        if tc is None:
            continue
        addresses.add(addr)
        counts[f'tc{tc}_positions'] += 1
        if not sbs.get(addr):
            counts['no_sbs_position_for_address'] += 1
        x,y = u['lat_e7']/1e7, u['lon_e7']/1e7
        for i, (_,a,b,kind) in enumerate(available.get(addr,())):
            if kind == '3' and abs(x-a)<2e-5 and abs(y-b)<2e-5:
                available[addr].pop(i)
                counts['control_one_to_one'] += 1
                break
    return dict(counts=counts, aircraft=len(addresses),
                control_lateness_ms=alt_meta.get('max_lateness_ms') if alt_meta else None,
                original_sbs=sum(len(sbs.get(h,())) for h in addresses),
                control_sbs=sum(len(other.get(h,())) for h in addresses) if alternate else None,
                independent_height_pairs=len(residuals['feet']),
                median_absolute_error_ft={k:statistics.median(v) if v else None for k,v in residuals.items()})


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=Path)
    p.add_argument('--make-control',type=Path)
    p.add_argument('--control-reference',type=Path)
    args = p.parse_args()
    if args.make_control:
        print(control(args.directory/'t.adsbrec', args.make_control))
    else:
        print(json.dumps(audit(args.directory, args.control_reference),indent=2))

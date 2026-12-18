"""Stream length-prefixed adsb-replay --out files, including track deletions."""
import collections
import json
import gzip
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'protocol/generated'))
import feed_messages as wire


def check(u):
    if u.get('update_mask', 0) & 1 and (
            abs(u['lat_e7']) > 900000000 or abs(u['lon_e7']) > 1800000000):
        raise ValueError('invalid updated coordinates')
    heading, speed, flags = u['heading_cdeg'], u['airspeed_kt'], u['flags']
    if not (0 <= heading < 36000 or heading == 65535) or not 0 <= speed <= 65535:
        raise ValueError('invalid air data')
    if (flags & 16 and heading == 65535) or (flags & 32 and speed == 65535):
        raise ValueError('reference without value')
    if flags & 64 and (flags & 48 or 65535 in (heading, speed)):
        raise ValueError('Comm-B requires magnetic heading and IAS')
    if u['adsb_version'] not in (*range(8), 255):
        raise ValueError('invalid version')
    for field, maximum in [('nic', 11), ('nac_p', 11), ('sil', 7), ('nuc_p', 9)]:
        if not 0 <= u[field] <= maximum:
            raise ValueError(field)


def events(path, verify=False):
    with open(path, 'rb') as probe:
        compressed = probe.read(2) == b'\x1f\x8b'
    with (gzip.open if compressed else open)(path, 'rb') as f:
        while prefix := f.read(2):
            size = int.from_bytes(prefix, 'little')
            raw = f.read(size)
            if len(prefix) != 2 or len(raw) != size or raw[:2] not in (b'U\x01', b'D\x01'):
                raise ValueError(f'bad record ending at {f.tell()}')
            if raw[0] == ord('D') and size == 16:
                deletion = wire.decode_track_delete(raw)
                if verify and wire.encode_track_delete(deletion) != raw:
                    raise ValueError('Python delete round trip')
                yield deletion
            elif raw[0] == ord('U') and size == 72:
                u = wire.decode_track_update(raw)
                if verify:
                    check(u)
                    if wire.encode_track_update(u) != raw:
                        raise ValueError('Python round trip')
                yield u
            else:
                raise ValueError('wrong wire size')


if __name__ == '__main__':
    counts = collections.Counter()
    for event in events(sys.argv[1], True):
        if 'update_mask' in event:
            counts['updates'] += 1
            counts[f"version_{event['adsb_version']}"] += 1
            counts[f"air_flags_{event['flags'] & 112}"] += 1
    if not counts:
        sys.exit('no updates')
    print(json.dumps(counts))

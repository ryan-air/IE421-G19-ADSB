#!/usr/bin/env python3
"""Label paired Kalman replay candidates against the other receiver's clean DF17."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import median

from beast_frames import beast_frames


TOLERANCE = 20  # Beast ticks, or four input samples at 2.4 MS/s
TICKS_PER_SECOND = 12_000_000


def df17(path):
    return [(stamp if stamp < 1 << 47 else stamp - (1 << 48), payload)
            for stamp, payload, _ in beast_frames(path.read_bytes())
            if len(payload) == 28 and int(payload[:2], 16) >> 3 == 17]


def index(frames):
    positions = defaultdict(list)
    for tick, payload in frames:
        positions[payload].append(tick)
    for stamps in positions.values():
        stamps.sort()
    return positions


def type_code(payload):
    return int(payload[8:10], 16) >> 3


def airborne(payload):
    return 9 <= type_code(payload) <= 18 or 20 <= type_code(payload) <= 22


def has_ground_velocity(payload):
    me = int(payload[8:22], 16)
    return (type_code(payload) == 19 and ((me >> 48) & 7) in (1, 2)
            and ((me >> 32) & 1023) != 0 and ((me >> 21) & 1023) != 0)


def fit_offset(local, remote):
    choices = [stamps[0] - remote[payload][0] for payload, stamps in local.items()
               if len(stamps) == 1 and len(remote.get(payload, [])) == 1]
    if len(choices) < 3:
        raise ValueError('fewer than three unique exact DF17 timing anchors')
    offset = median(choices)
    errors = sorted(abs(value - offset) for value in choices if abs(value - offset) <= TOLERANCE)
    if len(errors) * 2 <= len(choices):
        raise ValueError(f'only {len(errors)}/{len(choices)} timing anchors agree within four samples')
    return offset, len(errors), errors[math.ceil(len(errors) * 0.99) - 1]


def contains(messages, tick, payload):
    stamps = messages.get(payload, ())
    begin = bisect_left(stamps, tick - TOLERANCE)
    return begin < len(stamps) and stamps[begin] <= tick + TOLERANCE


def label(reference, tick, payload):
    rows = reference[payload[2:8]]
    begin = bisect_left(rows, (tick - TOLERANCE, ''))
    end = bisect_right(rows, (tick + TOLERANCE, 'G'))  # all payloads are uppercase hexadecimal
    payloads = {value for _, value in rows[begin:end]}
    if payload in payloads:
        return 'exact'
    if len(payloads) == 1:
        return 'conflicting'
    return 'unverified'


def percentile(values, fraction):
    return sorted(values)[math.ceil(len(values) * fraction) - 1] if values else None


def match_difference(first, second):
    """One-to-one earliest-feasible match per payload on the same sample clock."""
    missing = 0
    for payload, ticks in first.items():
        other = second.get(payload, ())
        j = 0
        for tick in ticks:
            while j < len(other) and other[j] < tick - TOLERANCE:
                j += 1
            if j < len(other) and other[j] <= tick + TOLERANCE:
                j += 1
            else:
                missing += 1
    return missing


def summarize_channel(folders, channel, local_clean, remote_clean, writer):
    offset, anchors, p99 = (fit_offset(index(local_clean), index(remote_clean))
                            if remote_clean is not None else (None, 0, None))
    reference = defaultdict(list)
    for tick, payload in remote_clean or ():
        reference[payload[2:8]].append((tick, payload))
    for rows in reference.values():
        rows.sort()

    velocity = defaultdict(list)
    for tick, payload in local_clean:
        if has_ground_velocity(payload):
            velocity[payload[2:8]].append(tick)
    for stamps in velocity.values():
        stamps.sort()

    decoded = {mode: index(df17(folder / f'{channel}-{mode}.beast')) for mode, folder in folders.items()}
    positions = {mode: {p: ts for p, ts in groups.items() if airborne(p)} for mode, groups in decoded.items()}
    result = {'clock_offset_ticks': offset, 'clean_alignment_anchors': anchors, 'alignment_p99_ticks': p99}
    for mode, folder in folders.items():
        if mode == 'ordinary':
            continue
        selected = Counter()
        additional = Counter()
        additional_vs_legacy = Counter()
        by_label = Counter()
        groups = defaultdict(set)
        unique = {}
        distributions = defaultdict(list)
        with (folder / f'{channel}-{mode}.csv').open() as trace:
            for row in csv.DictReader(trace):
                sample = float(row['sample'])
                tick = round(5 * sample)
                payload = row['payload']
                truth = label(reference, tick - offset, payload) if offset is not None else 'unverified'
                if row['event'] == 'emitted':
                    selected[truth] += 1
                    if not contains(decoded['ordinary'], tick, payload):
                        additional[truth] += 1
                    if not contains(decoded['legacy'], tick, payload):
                        additional_vs_legacy[truth] += 1
                    continue
                groups[tick, payload[2:8]].add(payload)
                event = tick, payload
                stamps = velocity[payload[2:8]]
                prior = bisect_left(stamps, tick)
                velocity_age = (tick - stamps[prior - 1]) / TICKS_PER_SECOND if prior else None
                if writer:
                    writer.writerow(dict(channel=channel, mode=mode, label=truth, clean_tc19_age_s=velocity_age, **row))
                rf_cost = float(row['rf_cost'])
                if event not in unique or rf_cost < unique[event][0]:
                    unique[event] = (rf_cost, truth, float(row['reference_age_s']), velocity_age,
                                     float(row['innovation_squared']))
        for rf_cost, truth, age, velocity_age, nis in unique.values():
            by_label[truth] += 1
            if truth != 'unverified':
                age_band = '0-1s' if age < 1 else '1-3s' if age < 3 else '3-10s'
                rf_band = 'rf<6' if rf_cost < 6 else 'rf>=6'
                recent = 'tc19<=2s' if velocity_age is not None and velocity_age <= 2 else 'tc19-old-or-missing'
                distributions[(truth, age_band, rf_band, recent)].append(nis)
        result[mode] = {
            'airborne_outputs': sum(map(len, positions[mode].values())),
            'ordinary_airborne_lost': match_difference(positions['ordinary'], positions[mode]),
            'ordinary_df17_lost': match_difference(decoded['ordinary'], decoded[mode]),
            'legacy_airborne_lost': match_difference(positions['legacy'], positions[mode]),
            'airborne_added_vs_legacy': match_difference(positions[mode], positions['legacy']),
            'emitted_extended': dict(selected),
            'extended_added_vs_ordinary': dict(additional),
            'extended_added_vs_legacy': dict(additional_vs_legacy),
            'candidate_payloads_by_label': dict(by_label),
            'candidate_sample_icao_groups': len(groups),
            'groups_with_competing_payloads': sum(len(payloads) > 1 for payloads in groups.values()),
            'innovation_strata': [dict(label=key[0], reference_age=key[1], rf_cost=key[2], tc19=key[3],
                                       rows=len(vals), p95_nis=percentile(vals, 0.95))
                                  for key, vals in sorted(distributions.items())],
        }
        if mode == 'wide' and 'rank-10' in positions:
            result[mode]['airborne_added_vs_rank_10'] = match_difference(positions[mode], positions['rank-10'])
            result[mode]['rank_10_airborne_lost'] = match_difference(positions['rank-10'], positions[mode])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('replay', type=Path)
    parser.add_argument('--extra', type=Path, action='append', default=[],
                        help='additional decoded modes from the same pair; repeat for multiple replays')
    parser.add_argument('--reference-beast', type=Path,
                        help='optional clean external decode of a single-channel recording')
    parser.add_argument('--labels', type=Path, help='write candidate labels and strata inputs to a new CSV')
    args = parser.parse_args()
    primary = json.loads((args.replay / 'manifest.json').read_text())
    if not {'clean', 'ordinary', 'legacy'}.issubset(primary['modes']):
        parser.error('primary replay needs clean, ordinary and legacy modes')
    channels = sorted(primary['channel_bytes'])
    if args.reference_beast and len(channels) != 1:
        parser.error('--reference-beast requires a single-channel replay')
    external = df17(args.reference_beast) if args.reference_beast else None
    clean = {channel: df17(args.replay / f'{channel}-clean.beast') for channel in channels}
    folders = {mode: args.replay for mode in primary['modes'] if mode != 'clean'}
    for additional in args.extra:
        extra = json.loads((additional / 'manifest.json').read_text())
        for key in ('archive', 'raw', 'zip', 'zip_members', 'channel_bytes', 'sample_rate_hz', 'format'):
            if primary.get(key) != extra.get(key):
                parser.error(f'replays disagree in {key}')
        for mode in extra['modes']:
            if mode in folders or mode == 'clean':
                parser.error(f'extra replay repeats {mode}')
            folders[mode] = additional
    def summarize(writer=None):
        result = {}
        for local in channels:
            companion = clean.get('rx2' if local == 'rx1' else 'rx1')
            reference = companion if companion is not None else external
            summary = summarize_channel(folders, local, clean[local], reference, writer)
            summary['reference'] = ('companion_iq' if companion is not None else
                                    'external_decode' if external is not None else None)
            result[local] = summary
        return result

    if args.labels:
        with args.labels.open('x', newline='') as labels:
            with (args.replay / f'{channels[0]}-legacy.csv').open() as trace:
                fields = next(csv.reader(trace))
            writer = csv.DictWriter(labels, ['channel', 'mode', 'label', 'clean_tc19_age_s', *fields])
            writer.writeheader()
            result = summarize(writer)
    else:
        result = summarize()
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()

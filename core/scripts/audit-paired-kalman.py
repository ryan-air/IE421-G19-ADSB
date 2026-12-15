#!/usr/bin/env python3
"""Re-decode the companion IQ near extended repairs, using only event timing."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
import importlib.util
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import zipfile

from beast_frames import beast_frames


SPEC = importlib.util.spec_from_file_location('paired_score', Path(__file__).with_name('score-paired-kalman.py'))
score = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(score)

RATE = 2_400_000
STRIDE = 4
BEAST_TICKS_PER_SAMPLE = 5
BEFORE = 16_384
AFTER = 4096
CONTROL_SHIFT = 4096
PROFILES = {
    'normal': (),
    'relaxed': ('--min-signal', '1.5', '--pulse-quiet', '1.05', '--gate', '0.75'),
    'weak': ('--min-signal', '1.2', '--pulse-quiet', '1', '--gate', '0.6'),
}


def select_events(primary, fallback):
    clean = {rx: score.df17(primary / f'{rx}-clean.beast') for rx in ('rx1', 'rx2')}
    events = []
    for local, other in (('rx1', 'rx2'), ('rx2', 'rx1')):
        previous = score.index(score.df17(primary / f'{local}-legacy.beast'))
        offset, _, _ = score.fit_offset(score.index(clean[local]), score.index(clean[other]))
        references = defaultdict(list)
        for tick, payload in clean[other]:
            references[payload[2:8]].append((tick, payload))
        for rows in references.values():
            rows.sort()
        with (fallback / f'{local}-fallback.csv').open() as trace:
            for row in csv.DictReader(trace):
                if row['event'] != 'emitted':
                    continue
                payload = row['payload']
                tick = round(BEAST_TICKS_PER_SAMPLE * float(row['sample']))
                if score.contains(previous, tick, payload):
                    continue
                remote_tick = tick - offset
                initial = score.label(references, remote_tick, payload)
                cases = [(initial, remote_tick)]
                # Shift each confirmed transmission to a nearby empty time as a control.
                if initial == 'exact':
                    shifted = remote_tick + BEAST_TICKS_PER_SAMPLE * CONTROL_SHIFT
                    if score.label(references, shifted, payload) == 'unverified':
                        cases.append(('time-shift', shifted))
                for kind, at in cases:
                    events.append(dict(id=len(events), local=local, remote=other, kind=kind,
                                       expected_tick=at, payload=payload))
    return events


def read_exact(source, size, keep):
    blocks = []
    while size:
        block = source.read(min(size, 1024 * 1024))
        if not block:
            raise ValueError('IQ stream ended inside a requested range')
        if keep:
            blocks.append(block)
        size -= len(block)
    return b''.join(blocks) if keep else None


def extract(source, size, remote, events, directory):
    ranges = []
    for event in events:
        if event['remote'] != remote:
            continue
        center = round(event['expected_tick'] / BEAST_TICKS_PER_SAMPLE)
        start = max(0, center - BEFORE)
        end = min(size // STRIDE, center + AFTER)
        if end <= start:
            raise ValueError(f'window outside the IQ stream for event {event["id"]}')
        event['start'] = start
        ranges.append((start * STRIDE, end * STRIDE, event['id']))
    batches = []
    for start, end, number in sorted(ranges):
        if batches and start <= batches[-1][1]:
            batches[-1][1] = max(end, batches[-1][1])
            batches[-1][2].append((start, end, number))
        else:
            batches.append([start, end, [(start, end, number)]])
    cursor = 0
    for lo, hi, members in batches:
        read_exact(source, lo - cursor, False)
        data = read_exact(source, hi - lo, True)
        cursor = hi
        for start, end, number in members:
            (directory / f'{number}.iq').write_bytes(data[start-lo:end-lo])


def extract_all(manifest, events, directory):
    if manifest['sample_rate_hz'] != RATE or manifest['format'] != 'sc16q11':
        raise ValueError('audit expects 2.4 MS/s SC16Q11 inputs')
    expected = manifest['channel_bytes']
    if manifest.get('zip'):
        with zipfile.ZipFile(manifest['zip']) as capture:
            for remote, member in manifest['zip_members'].items():
                if capture.getinfo(member).file_size != expected[remote]:
                    raise ValueError(f'{member} differs in size from the replay manifest')
                with capture.open(member) as source:
                    extract(source, expected[remote], remote, events, directory)
        return
    if manifest['raw']:
        for remote, path in zip(('rx1', 'rx2'), map(Path, manifest['raw'])):
            if path.stat().st_size != expected[remote]:
                raise ValueError(f'{path} differs in size from the replay manifest')
            with path.open('rb') as source:
                extract(source, expected[remote], remote, events, directory)
        return

    found = set()
    with subprocess.Popen(['gzip', '-dc', manifest['archive']], stdout=subprocess.PIPE, bufsize=1024*1024) as gzip:
        try:
            with tarfile.open(fileobj=gzip.stdout, mode='r|', bufsize=1024*1024) as archive:
                for member in archive:
                    remote = Path(member.name).stem.rsplit('_', 1)[-1]
                    if not member.isfile() or remote not in expected:
                        continue
                    if remote in found or member.size != expected[remote]:
                        raise ValueError(f'unexpected archive member {member.name}')
                    print(f'Reading candidate windows from {member.name}', flush=True)
                    with archive.extractfile(member) as source:
                        extract(source, member.size, remote, events, directory)
                    found.add(remote)
            while gzip.stdout.read(4 * 1024**2):
                pass
            if gzip.wait() != 0 or found != set(expected):
                raise ValueError('paired archive did not validate')
        finally:
            if gzip.poll() is None:
                gzip.terminate()


def audit(event, directory, decoder):
    labels = {}
    other_icao = False
    center = event['expected_tick'] - BEAST_TICKS_PER_SAMPLE * event['start']
    for name, profile in PROFILES.items():
        proc = subprocess.run([str(decoder), str(directory / f'{event["id"]}.iq'), '--format', 'sc16q11',
                               '--rate', str(RATE), '--weak-bits', '0', '--beast', '-', '--quiet', *profile],
                              capture_output=True, check=True)
        payloads = {payload for tick, payload, _ in beast_frames(proc.stdout)
                    if abs(tick - center) <= score.TOLERANCE and len(payload) == 28
                    and int(payload[:2], 16) >> 3 == 17}
        other_icao |= any(p[2:8] != event['payload'][2:8] for p in payloads)
        matches = {p for p in payloads if p[2:8] == event['payload'][2:8]}
        if len(matches) > 1:
            labels[name] = 'ambiguous'
        elif event['payload'] in matches:
            labels[name] = 'exact'
        elif len(matches) == 1:
            labels[name] = 'conflicting'
        else:
            labels[name] = 'unverified'
    observed = set(labels.values()) - {'unverified'}
    outcome = observed.pop() if len(observed) == 1 else 'ambiguous' if observed else 'unverified'
    return dict(event, **labels, outcome=outcome, other_icao_seen=other_icao)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('primary', type=Path)
    parser.add_argument('fallback', type=Path)
    parser.add_argument('--decoder', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='new CSV file')
    args = parser.parse_args()
    manifest = json.loads((args.primary / 'manifest.json').read_text())
    fallback = json.loads((args.fallback / 'manifest.json').read_text())
    for key in ('archive', 'raw', 'zip', 'zip_members', 'channel_bytes', 'sample_rate_hz', 'format'):
        if manifest.get(key) != fallback.get(key):
            parser.error(f'replays disagree in {key}')
    events = select_events(args.primary, args.fallback)
    if not events:
        parser.error('no additions to audit')
    if args.output.exists():
        parser.error(f'output already exists: {args.output}')
    print('Events', Counter(event['kind'] for event in events), flush=True)
    with tempfile.TemporaryDirectory(prefix='adsb-paired-audit-') as temp:
        directory = Path(temp)
        extract_all(manifest, events, directory)
        with ThreadPoolExecutor(max_workers=6) as workers:
            results = list(workers.map(lambda event: audit(event, directory, args.decoder), events))
    with args.output.open('x', newline='') as out:
        writer = csv.DictWriter(out, list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    counts = defaultdict(Counter)
    for result in results:
        counts[result['kind']][result['outcome']] += 1
    print(json.dumps(counts, indent=2))


if __name__ == '__main__':
    main()

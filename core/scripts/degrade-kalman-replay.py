#!/usr/bin/env python3
"""Measure repair accuracy after controlled changes to previously decoded real IQ."""

import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import contextmanager
import csv
import importlib.util
import json
from pathlib import Path
import random
import zipfile

import numpy as np

from beast_frames import beast_frames


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


replay = load_script('paired-kalman-replay')
score = load_script('score-paired-kalman')
STRIDE = 4
TICKS_PER_SAMPLE = 5
SAMPLE_RATE = 2_400_000
QUIET = 96
LEADING = 6
TRAILING = 300
ISOLATION = 330 * TICKS_PER_SAMPLE
WARMUP = 12 * score.TICKS_PER_SECOND
MODES = ('ordinary', 'legacy', 'fallback')
TARGET_RATIOS = (2.5, 3.5, 4.5, 6.0, 8.0)
OVERLAP_DELAYS = (24, 72, 144, 240)
OVERLAP_RATIOS = (0.15, 0.30, 0.50, 0.80)
BURST = LEADING + TRAILING


def select_targets(folder, channel, paired, seed, overlap):
    clean = sorted((tick, payload) for tick, payload, _ in
                   beast_frames((folder / f'{channel}-clean.beast').read_bytes()))
    other = None
    if paired:
        companion = 'rx2' if channel == 'rx1' else 'rx1'
        local_df17 = score.index(score.df17(folder / f'{channel}-clean.beast'))
        other = score.index(score.df17(folder / f'{companion}-clean.beast'))
        offset, _, _ = score.fit_offset(local_df17, other)
    by_interval = defaultdict(list)
    isolation = ISOLATION + (max(OVERLAP_DELAYS) * TICKS_PER_SAMPLE if overlap else 0)
    for i in range(1, len(clean) - 1):
        tick, payload = clean[i]
        if (tick < WARMUP or len(payload) != 28 or int(payload[:2], 16) >> 3 != 17 or
                not score.airborne(payload) or tick - clean[i-1][0] < isolation or
                clean[i+1][0] - tick < isolation):
            continue
        if other is not None and not score.contains(other, tick - offset, payload):
            continue
        by_interval[tick // (score.TICKS_PER_SECOND // 4)].append((tick, payload))
    rng = random.Random(seed)
    targets = []
    last = {}
    for interval in sorted(by_interval):
        eligible = [(tick, payload) for tick, payload in by_interval[interval]
                    if tick - last.get(payload[2:8], -WARMUP) >= WARMUP and
                    (not targets or tick - targets[-1]['tick'] >= isolation * 2)]
        if eligible:
            tick, payload = rng.choice(eligible)
            last[payload[2:8]] = tick
            erased = rng.randrange(8) == 0
            targets.append(dict(tick=tick, payload=payload, erased=erased,
                                target_ratio=0.0 if erased else rng.choice(TARGET_RATIOS)))
    return targets


def donor_bursts(folder, channel, manifest):
    limit = 2 * SAMPLE_RATE
    with open_channel(manifest, channel) as source:
        samples = np.frombuffer(source.read(limit * STRIDE), dtype='<i2').reshape((-1, 2))
    clean = sorted((tick, payload, signal) for tick, payload, signal in
                   beast_frames((folder / f'{channel}-clean.beast').read_bytes())
                   if tick < limit * TICKS_PER_SAMPLE)
    candidates = [(signal, tick, payload) for i, (tick, payload, signal) in enumerate(clean[1:-1], 1)
                  if len(payload) == 28 and int(payload[:2], 16) >> 3 == 17 and
                  tick - clean[i-1][0] >= ISOLATION and clean[i+1][0] - tick >= ISOLATION]
    donors = []
    for _, tick, payload in sorted(candidates, reverse=True)[:12]:
        start = round(tick / TICKS_PER_SAMPLE) - LEADING
        if start < QUIET or start + BURST > len(samples):
            continue
        dc = np.median(samples[start-QUIET:start], axis=0)
        burst = samples[start:start+BURST] - dc
        level = np.quantile(np.hypot(burst[:, 0], burst[:, 1]), 0.90)
        if level > 0:
            donors.append((payload, burst / level))
    if not donors:
        raise ValueError(f'no clean overlap donors in the first two seconds of {folder} {channel}')
    return donors


class ImpairedSource:
    def __init__(self, source, size, targets, seed, donors):
        self.source = source
        self.size = size
        self.pos = 0
        self.rng = np.random.default_rng(seed)
        self.donors = donors
        self.targets = iter(targets)
        self.target = next(self.targets, None)

    def read(self, size):
        end = min(self.size, self.pos + size)
        edits = []
        while self.target is not None:
            center = round(self.target['tick'] / TICKS_PER_SAMPLE)
            start = (center - LEADING - QUIET) * STRIDE
            stop = (center + TRAILING + (max(OVERLAP_DELAYS) if self.donors else 0)) * STRIDE
            if start >= end:
                break
            if stop > self.size:
                self.target['gain'] = 1.0
                self.target['applied'] = False
            elif stop > end:
                end = start
                break
            else:
                edits.append((start - self.pos, stop - self.pos, self.target))
            self.target = next(self.targets, None)
        block = self.source.read(end - self.pos)
        if len(block) != end - self.pos:
            raise ValueError('unexpected end of IQ')
        self.pos = end
        if edits:
            block = bytearray(block)
            for start, stop, target in edits:
                self.impair(memoryview(block)[start:stop], target)
        return block

    def impair(self, region, target):
        iq = np.frombuffer(region, dtype='<i2').reshape((-1, 2))
        background = iq[:QUIET].astype(float)
        dc = np.median(background, axis=0)
        sigma = np.maximum(1.0, np.median(np.abs(background - dc), axis=0) * 1.4826)
        burst = iq[QUIET:QUIET+BURST]
        centered = burst.astype(float) - dc
        level = np.quantile(np.hypot(centered[:, 0], centered[:, 1]), 0.90)
        gain = min(1.0, target['target_ratio'] * np.linalg.norm(sigma) / max(1.0, level))
        target['gain'] = float(gain)
        target['applied'] = bool(gain < 1.0)
        if gain < 1.0 or self.donors:
            noise = self.rng.normal(size=centered.shape) * sigma * np.sqrt(1.0 - gain * gain)
            mixed = iq[QUIET:].astype(float)
            mixed[:BURST] = dc + gain * centered + noise
            if self.donors and not target['erased']:
                delay = int(self.rng.choice(OVERLAP_DELAYS))
                payload, donor = self.donors[self.rng.integers(len(self.donors))]
                ratio = float(self.rng.choice(OVERLAP_RATIOS))
                mixed[delay:delay+BURST] += ratio * gain * level * donor
                target.update(donor_payload=payload, delay_samples=delay, overlap_ratio=ratio,
                              applied=True)
            iq[QUIET:] = np.clip(np.rint(mixed), -2048, 2047)


@contextmanager
def open_channel(manifest, channel):
    if manifest.get('zip'):
        with zipfile.ZipFile(manifest['zip']) as archive, archive.open(manifest['zip_members'][channel]) as stream:
            yield stream
    else:
        raw = dict(zip(sorted(manifest['channel_bytes']), manifest['raw']))
        with Path(raw[channel]).open('rb') as stream:
            yield stream


def summarize(output, channel, targets):
    for mode in MODES:
        decoded = sorted(score.df17(output / f'{channel}-{mode}.beast'))
        for target in targets:
            tick = target['tick']
            begin = bisect_left(decoded, (tick - score.TOLERANCE, ''))
            end = bisect_right(decoded, (tick + score.TOLERANCE, 'G'))
            payloads = {payload for _, payload in decoded[begin:end]}
            target[f'{mode}_exact'] = not target['erased'] and target['payload'] in payloads
            target[f'{mode}_wrong'] = bool(payloads if target['erased'] else payloads - {target['payload']})
    with (output / f'{channel}-targets.csv').open('x', newline='') as out:
        fields = list(dict.fromkeys(key for target in targets for key in target))
        writer = csv.DictWriter(out, fields)
        writer.writeheader()
        writer.writerows(targets)
    print(f'{channel}: {sum(target["applied"] and not target["erased"] for target in targets)} attenuated, '
          f'{sum(target["applied"] and target["erased"] for target in targets)} erased', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('replay', type=Path, nargs='+', help='replay directories containing clean Beast and manifests')
    parser.add_argument('--decoder', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=5812)
    parser.add_argument('--overlap', action='store_true',
                        help='overlay a delayed clean burst from the same recording')
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True)
    for folder in args.replay:
        manifest = json.loads((folder / 'manifest.json').read_text())
        if (manifest['format'], manifest['sample_rate_hz']) != ('sc16q11', SAMPLE_RATE):
            parser.error(f'expected SC16Q11 at 2.4 MS/s in {folder}')
        output = args.output / folder.name
        output.mkdir()
        sizes = manifest['channel_bytes']
        for channel, size in sorted(sizes.items()):
            targets = select_targets(folder, channel, len(sizes) == 2, args.seed, args.overlap)
            if not targets:
                raise ValueError(f'no eligible targets in {folder} {channel}')
            print(f'{folder.name} {channel}: {len(targets)} targets', flush=True)
            donors = donor_bursts(folder, channel, manifest) if args.overlap else ()
            with open_channel(manifest, channel) as raw:
                replay.decode_channel(ImpairedSource(raw, size, targets, args.seed, donors), size,
                                      channel, output, args.decoder, MODES)
            summarize(output, channel, targets)
        (output / 'manifest.json').write_text(json.dumps({
            'source_replay': str(folder),
            'decoder': str(args.decoder),
            'seed': args.seed,
            'modes': {mode: replay.MODES[mode] for mode in MODES},
            'target_ratios': TARGET_RATIOS,
            'overlap': args.overlap,
            'overlap_delays_samples': OVERLAP_DELAYS if args.overlap else None,
            'overlap_ratios': OVERLAP_RATIOS if args.overlap else None,
            'paired_truth': len(sizes) == 2,
        }, indent=2) + '\n')


if __name__ == '__main__':
    main()

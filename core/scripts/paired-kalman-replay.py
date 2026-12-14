#!/usr/bin/env python3
"""Replay two aligned 2.4 MS/s SC16Q11 channels without extracting a full archive."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tarfile


MODES = {
    'clean': ('--weak-bits', '0'),
    'ordinary': ('--no-track-position-prior',),
    'legacy': (),
    'rank': ('--kalman-repair-rank',),
    'rank-10': ('--kalman-repair-rank', '--kalman-repair-nis-max', '10'),
    'wide': ('--kalman-repair-rank', '--kalman-repair-nis-max', '10', '--kalman-repair-pool', '24'),
    'fallback': ('--kalman-repair-fallback', '--kalman-repair-nis-max', '10', '--kalman-repair-pool', '24'),
}
BASE_MODES = ('clean', 'ordinary', 'legacy', 'rank')
BLOCK_BYTES = 1024 * 1024


def decode_channel(source, size, channel, output, decoder, modes):
    if size == 0 or size % 4:
        raise ValueError(f'{channel} does not contain complete SC16Q11 samples')
    processes = []
    with ExitStack() as stack:
        try:
            for mode in modes:
                stem = output / f'{channel}-{mode}'
                command = [str(decoder), '-', '--format', 'sc16q11', '--rate', '2400000',
                           '--beast', str(stem.with_suffix('.beast')), *MODES[mode]]
                if mode not in ('clean', 'ordinary'):
                    command += ['--position-repair-trace', str(stem.with_suffix('.csv'))]
                log = stack.enter_context(stem.with_suffix('.log').open('wb'))
                processes.append((mode, subprocess.Popen(command, stdin=subprocess.PIPE, stderr=log)))
            remaining = size
            while remaining:
                block = source.read(min(BLOCK_BYTES, remaining))
                if not block:
                    raise ValueError(f'{channel} ended with {remaining} bytes unread')
                for _, process in processes:
                    process.stdin.write(block)
                remaining -= len(block)
            for _, process in processes:
                process.stdin.close()
            results = [(mode, process.wait()) for mode, process in processes]
            if any(code for _, code in results):
                raise RuntimeError(f'{channel} decoder failed: {results}; see logs in {output}')
        finally:
            for _, process in processes:
                if process.poll() is None:
                    process.terminate()
                    process.wait()


def decode_archive(path, output, decoder, modes):
    sizes = {}
    with subprocess.Popen(['gzip', '-dc', str(path)], stdout=subprocess.PIPE, bufsize=BLOCK_BYTES) as gzip:
        try:
            with tarfile.open(fileobj=gzip.stdout, mode='r|', bufsize=BLOCK_BYTES) as archive:
                for member in archive:
                    channel = Path(member.name).stem.rsplit('_', 1)[-1]
                    if not member.isfile() or channel not in ('rx1', 'rx2'):
                        continue
                    if channel in sizes:
                        raise ValueError(f'duplicate archive channel {channel}')
                    print(f'Replaying {member.name} ({member.size:,} bytes)', flush=True)
                    with archive.extractfile(member) as source:
                        decode_channel(source, member.size, channel, output, decoder, modes)
                    sizes[channel] = member.size
                    print(f'Finished {channel}', flush=True)
            while gzip.stdout.read(BLOCK_BYTES):
                pass
            if gzip.wait() != 0:
                raise RuntimeError('gzip archive integrity check failed')
        finally:
            if gzip.poll() is None:
                gzip.terminate()
    return sizes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--archive', type=Path, help='gzip tar with members ending in _rx1.dat and _rx2.dat')
    source.add_argument('--raw', type=Path, nargs=2, metavar=('RX1', 'RX2'), help='aligned raw channels')
    parser.add_argument('--decoder', type=Path, required=True)
    parser.add_argument('--mode', action='append', choices=MODES, help='run only the named mode; repeat to select several')
    parser.add_argument('--output', type=Path, required=True, help='new output directory for Beast files, traces and logs')
    args = parser.parse_args()
    modes = list(dict.fromkeys(args.mode or BASE_MODES))
    try:
        args.output.mkdir()
        if args.archive:
            sizes = decode_archive(args.archive, args.output, args.decoder, modes)
        else:
            sizes = {name: path.stat().st_size for name, path in zip(('rx1', 'rx2'), args.raw)}
            if len(set(sizes.values())) != 1:
                raise ValueError('raw channels have different lengths')
            for name, path in zip(('rx1', 'rx2'), args.raw):
                print(f'Replaying {path} ({sizes[name]:,} bytes)', flush=True)
                with path.open('rb') as stream:
                    decode_channel(stream, sizes[name], name, args.output, args.decoder, modes)
                print(f'Finished {name}', flush=True)
        if set(sizes) != {'rx1', 'rx2'} or len(set(sizes.values())) != 1:
            raise ValueError(f'expected two equal-length channels, found {sizes}')
        (args.output / 'manifest.json').write_text(json.dumps({
            'archive': str(args.archive) if args.archive else None,
            'raw': [str(path) for path in args.raw] if args.raw else None,
            'channel_bytes': sizes,
            'sample_rate_hz': 2400000,
            'format': 'sc16q11',
            'decoder': str(args.decoder),
            'modes': {mode: MODES[mode] for mode in modes},
        }, indent=2) + '\n')
    except (OSError, RuntimeError, ValueError, tarfile.TarError) as error:
        parser.exit(1, f'paired-kalman-replay: {error}\n')


if __name__ == '__main__':
    main()

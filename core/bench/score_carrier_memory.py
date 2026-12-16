"""Compare full-history and ten-second-reset forecasts on exactly the same clean bursts."""
import argparse
import csv
import sys
from collections import defaultdict, deque
from pathlib import Path

from score_carrier_forecasts import load_observations
from score_doppler_forecasts import percentile95


class CarrierHistory:
    def __init__(self):
        self.last_time = None
        self.n = 0

    def update(self, t, frequency):
        if self.last_time is None or t - self.last_time > 3:
            self.n = 1
            self.mean = self.kalman = frequency
            self.variance = 300.**2
            prediction = None
        else:
            prediction = (self.mean, self.kalman) if self.n >= 5 else None
            self.n += 1
            self.mean += (frequency - self.mean) / self.n
            self.variance += 100.**2 * (t - self.last_time)
            gain = self.variance / (self.variance + 300.**2)
            self.kalman += gain * (frequency - self.kalman)
            self.variance *= 1 - gain
        self.last_time = t
        return prediction


def collect_memory(observations):
    shared_errors = []
    rolling_errors = []
    addresses = set()
    continuous_count = 0
    per_block = defaultdict(list)
    for address, rows in observations.items():
        continuous = CarrierHistory()
        block_history = CarrierHistory()
        block = None
        recent = deque()
        for t, frequency in sorted(rows):
            if t == continuous.last_time:
                continue
            current_block = int(t // 10)
            if block != current_block:
                block = current_block
                block_history = CarrierHistory()
            if continuous.last_time is not None and t - continuous.last_time > 3:
                recent.clear()
            while recent and t - recent[0][0] > 10:
                recent.popleft()
            rolling = sum(f for _, f in recent) / len(recent) if len(recent) >= 5 else None
            full = continuous.update(t, frequency)
            short = block_history.update(t, frequency)
            continuous_count += full is not None
            if full is not None and rolling is not None:
                rolling_errors.append((abs(frequency - full[1]), abs(frequency - rolling)))
            recent.append((t, frequency))
            if full is not None and short is not None:
                errors = tuple(abs(frequency - forecast) for forecast in (*full, *short))
                shared_errors.append(errors)
                addresses.add(address)
                per_block[block].append(errors)
    return continuous_count, addresses, shared_errors, per_block, rolling_errors


def summarize(path):
    available, aircraft, errors, blocks, rolling = collect_memory(load_observations(path))
    # Window counts give each window one vote, even when traffic density differs.
    wins = [0, 0]
    ties = [0, 0]
    for block_errors in blocks.values():
        percentiles = [percentile95(col) for col in zip(*block_errors)]
        for index, offset in enumerate((0, 2)):
            wins[index] += percentiles[offset + 1] < percentiles[offset]
            ties[index] += percentiles[offset + 1] == percentiles[offset]
    pooled = [round(percentile95(col), 2) for col in zip(*errors)] if errors else [""] * 4
    rolling_p95 = [round(percentile95(col), 2) for col in zip(*rolling)] if rolling else ["", ""]
    return [path.stem, len(aircraft), available, len(errors), *pooled, len(blocks),
            wins[0], ties[0], wins[1], ties[1], len(rolling), *rolling_p95]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", type=Path, nargs="+")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow("clip aircraft continuous_eligible shared mean_full_p95_hz kf_full_p95_hz "
                    "mean_reset_p95_hz kf_reset_p95_hz scored_blocks kf_full_wins full_ties "
                    "kf_reset_wins reset_ties rolling_shared kf_p95_on_rolling_shared_hz mean_rolling_p95_hz".split())
    for clip in parser.parse_args().clips:
        writer.writerow(summarize(clip))

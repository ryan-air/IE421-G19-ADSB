"""Coordinate-cell index for one-to-one SBS diagnostics."""
import collections
import math

from compare_positions import MATCH_DEG


class Reports:
    """Index unconsumed SBS rows for one address by coordinate cell."""

    def __init__(self, rows):
        self.live = dict(enumerate(rows))
        self.cells = collections.defaultdict(dict)
        for key, (_, lat, lon, _) in self.live.items():
            self.cells[self.cell(lat, lon)][key] = None

    @staticmethod
    def cell(lat, lon):
        return math.floor(lat / MATCH_DEG), math.floor(lon / MATCH_DEG)

    def consume(self, time, lat, lon, limit):
        return self.pop_index(time, lat, lon, limit) is not None

    def pop_index(self, time, lat, lon, limit):
        """Return the consumed input ordinal, keeping equal reports distinct."""
        x, y = self.cell(lat, lon)
        best = None
        for i in range(x - 1, x + 2):
            for j in range(y - 1, y + 2):
                for key in self.cells.get((i, j), ()):
                    stamp, a, b, _ = self.live[key]
                    if abs(a - lat) >= MATCH_DEG or abs(b - lon) >= MATCH_DEG:
                        continue
                    distance = 0 if limit is None else abs(stamp - time)
                    if limit is not None and distance > limit:
                        continue
                    rank = distance, key
                    if best is None or rank < best:
                        best = rank
                    if limit is None:
                        break
        if best is None:
            return None
        _, key = best
        _, a, b, _ = self.live.pop(key)
        del self.cells[self.cell(a, b)][key]
        return key

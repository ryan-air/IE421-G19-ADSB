import gzip
import tempfile
import unittest
from pathlib import Path

from feed import events
from parked import intervals, scatter
from precision import estimate, interval_metrics, summarize


def stationary():
    for t in range(0, 301, 10):
        yield dict(icao=1, flags=10, update_mask=1, event_ts_ns=t*10**9,
                   gs_dkt=0, lat_e7=418000000, lon_e7=-876000000, nac_p=10)


class Precision(unittest.TestCase):
    def test_boundary(self):
        rows = list(stationary())
        self.assertEqual(scatter(rows)[1][10]['p95_m'], 0)
        for field, value in [('flags', 14), ('flags', 0), ('gs_dkt', 6),
                             ('nac_p', 0), ('update_mask', 32769), ('lat_e7', 419000000)]:
            invalid = rows.copy()
            invalid[12] = dict(invalid[12], **{field: value})
            self.assertFalse(list(intervals(invalid)), field)
        self.assertFalse(list(intervals(rows[:13]+rows[17:])))
        self.assertFalse(list(intervals(rows[:13]+[dict(icao=1)]+rows[13:])))

    def test_split_centers(self):
        samples = [(i, (41+q*.00001,-87), q) for i in range(12) for q in (9,10)]
        result = summarize([(1,samples)]*4+[(2,samples)])
        self.assertEqual(result['paired_10_minus_9'],dict(addresses=2, intervals=5, median_m=0))
        self.assertEqual(result['categories'][10]['displacement']['intervals'],0)

    def test_drift(self):
        points = [(t*10**9,(41+t/30000000,-87),9) for t in range(0,301,10)]
        [(q,r,d)] = interval_metrics(points)
        self.assertEqual(q,9)
        self.assertTrue(0 < r < d < 1.2)
        groups = {i:[i] for i in range(10)}
        self.assertEqual(estimate(groups),estimate(groups))
        self.assertEqual(estimate(groups)['median_m'],4.5)

    def test_truncated_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'data'
            for blob in (b'H', b'H\0U\1', gzip.compress(b'H\0U\1')):
                path.write_bytes(blob)
                with self.assertRaises(ValueError):
                    list(events(path))

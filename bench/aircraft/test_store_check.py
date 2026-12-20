import json
from pathlib import Path
import unittest
from unittest.mock import patch

from store_check import compare, measure


class StoreCheck(unittest.TestCase):
    def result(self, n, digest):
        data = '\n'.join(json.dumps(dict(pair=i, records=100, flat_seconds=.5,
                                         naive_seconds=1., hash=digest)) for i in range(n))
        with patch('store_check.subprocess.check_output',side_effect=['ref',data]):
            return compare('check',Path('tools'),'test')

    def test_measurement(self):
        self.assertEqual(self.result(4,'ref')['median_ns']['flat'],5000000)

    def test_missing_pair_or_hash_mismatch(self):
        for n,d in [(3,'ref'),(4,'wrong')]:
            with self.assertRaises(ValueError):
                self.result(n,d)

    def test_wrong_format(self):
        with self.assertRaises(ValueError):
            measure('check',Path('tools'),Path('unknown.dat'))

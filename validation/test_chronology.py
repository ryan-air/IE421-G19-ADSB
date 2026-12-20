from itertools import product
import unittest

from chronology import ordered


def exhaustive(rows, last=-1):
    if not rows:
        return 0
    return max([exhaustive(rows[1:], last)] +
               [1+exhaustive(rows[1:], j) for j in rows[0] if j > last])


class Chronology(unittest.TestCase):
    def test_all_three_by_four(self):
        for masks in product(range(16), repeat=3):
            rows = [[j for j in range(4) if mask & (1 << j)] for mask in masks]
            self.assertEqual(ordered(rows), exhaustive(rows))

import unittest
from shared_history import pair


class Clock(unittest.TestCase):
    def test_ties_boundaries_and_gaps(self):
        self.assertEqual(list(pair([0,30000,90000],[100,30101,40000,89900])),
                         [(0,0),(2,3)])
        self.assertEqual(list(pair([], [0])), [])
        self.assertEqual(list(pair([0,30000], [0,30000])), [(0,0),(1,1)])

    def test_ambiguous_or_unordered(self):
        for right in ([0,200],[30000,0],[0,0]):
            with self.assertRaises(ValueError):
                list(pair([10], right))

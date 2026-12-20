import unittest

from truth_residuals import distance, unique_tx


class Transmissions(unittest.TestCase):
    def test_single_inclusive(self):
        self.assertEqual(unique_tx([0], 10000000), 0)
        self.assertEqual(unique_tx([0,11000000], 11000000), 1)
        self.assertIsNone(unique_tx([0], 10000001))
        self.assertIsNone(unique_tx([1], 0))
        self.assertIsNone(unique_tx([0,1], 1))
        self.assertIsNone(unique_tx([], 0))

    def test_distance(self):
        self.assertAlmostEqual(distance(0,179.999,0,-179.999),222.39,places=2)
        self.assertAlmostEqual(distance(60,0,60,.001),55.60,places=2)
        self.assertEqual(distance(40,-87,40,-87),0)

import unittest
import numpy as np
from quality_contrast import paired, contrasts


class AddressBalance(unittest.TestCase):
    def test_equal_weight_and_sparse(self):
        r = paired([1, 1, 1, 2], [1, 1, 1, -3])
        self.assertEqual(r['delta_m'], -1)
        self.assertEqual(r['improved'], 1)
        self.assertNotIn('ci95_m', r)

    def test_constant_and_invalid(self):
        self.assertEqual(paired(np.arange(10), np.ones(10))['ci95_m'], [1, 1])
        with self.assertRaises(ValueError):
            paired([1], [np.nan])

    def test_pair_columns(self):
        x = np.zeros((2, 7))
        x[:, 3] = [0, 2]
        e = np.array([[3, 0, 0, 1, 0], [3, 0, 0, 5, 2]])
        r = contrasts(x, e)
        self.assertEqual(r['quality']['delta_m'], -2)
        self.assertEqual(r['hybrid_minus_kalman_by_group'][2]['delta_m'], 2)

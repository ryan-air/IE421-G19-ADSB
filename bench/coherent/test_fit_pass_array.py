"""Verify the phase convention and the directed three-dimensional fit on independent tracks."""
import unittest

import numpy as np

from fit_pass_array import WAVELENGTH, baseline, directions, fit


class ArrayFitTest(unittest.TestCase):
    def test_known_baseline_predicts_unseen_directions(self):
        rng = np.random.default_rng(73)
        az = rng.uniform(0, 360, 75)
        elevation = rng.uniform(5, 55, 75)
        u = baseline(np.column_stack((az, elevation, np.ones(len(az)))))
        truth = baseline(np.array([72., 8., 3.05]))
        phi = 2*np.pi / WAVELENGTH * (u @ truth) + .7
        phase = np.angle(np.exp(1j*phi))
        ids = np.repeat(np.arange(15), 5)
        train = ids < 12
        best, _, _ = fit(u[train], phase[train], ids[train], 3.048, True)
        prediction = np.radians(best['offsetDeg']) + 2*np.pi / WAVELENGTH * (u[~train] @ best['enuM'])
        self.assertLess(np.max(np.abs(np.angle(np.exp(1j*(phase[~train]-prediction))))), .01)
        np.testing.assert_allclose(best['enuM'], truth, atol=.001)

    def test_site_frame(self):
        pos = np.array([[0,0,100/.3048], [.001,0,0], [0,.001,0]])
        u = directions([0,0,0], pos, 0)
        np.testing.assert_allclose(u, [[0,0,1],[0,1,0],[1,0,0]], atol=1e-4)

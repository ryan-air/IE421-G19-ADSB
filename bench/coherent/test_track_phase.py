"""Boundary and sign checks for the phase weights applied to recorded RX2 IQ."""
import math
import unittest

import numpy as np

from track_phase import RATE, phase_radians


class TrackPhaseTest(unittest.TestCase):
    def test_independent_fits_switch_at_the_first_sample_of_each_second(self):
        row = dict(start=24, phaseFits=[dict(phaseRad=.2, rateRadPerSec=.5),
                                        dict(phaseRad=-1., rateRadPerSec=-.25)])
        samples = np.array([24*RATE-5, 24*RATE, 25*RATE-1, 25*RATE, 26*RATE+1])
        np.testing.assert_allclose(phase_radians(row, samples),
                                   [.2-.5*5/RATE, .2, .7-.5/RATE, -1., -1.25-.25/RATE])

    def test_fixed_phase_uses_the_same_rx2_rotation_as_the_original_checker(self):
        self.assertAlmostEqual(phase_radians(dict(rx2AppliedDeg=-90), np.arange(10)), math.pi/2)

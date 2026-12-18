"""Controls for local noise rejection and coherent frame-average SNR."""
import math
import unittest

import numpy as np

from measure_pass import BURST, GAP, GUARD, burst_snr, matched_fit
from track_pass import coherent


class BurstSnrTest(unittest.TestCase):
    def test_fixed_power_and_invalid_guards(self):
        guard = np.full(GUARD, math.sqrt(math.log(2)))
        sample = np.r_[guard, np.zeros(GAP), np.full(BURST, math.sqrt(11))]
        self.assertEqual(burst_snr(sample, 1), 10)
        sample[:GUARD // 4] *= 4
        self.assertIsNone(burst_snr(sample, 1))
        sample[:GUARD] = guard
        sample[-BURST:] = 0.1
        self.assertIsNone(burst_snr(sample, 1))

    def test_frozen_steering_phase_with_independent_noise(self):
        rng = np.random.default_rng(73)
        estimates = []
        for _ in range(200):
            n = BURST + GAP + GUARD
            a, b = (rng.normal(size=(2, n)) + 1j * rng.normal(size=(2, n))) / math.sqrt(2)
            a[-BURST:] += 4
            b[-BURST:] += 4j
            beam = coherent(a, b, 1, 1, math.pi / 2)
            scores = [burst_snr(x, 1) for x in (a, b, beam)]
            if None not in scores:
                estimates.append(scores)
        rx1, rx2, beam = np.median(estimates, axis=0)
        self.assertAlmostEqual(rx1, 10 * math.log10(16), delta=.3)
        self.assertAlmostEqual(rx2, rx1, delta=.3)
        self.assertAlmostEqual(beam - rx1, 3.01, delta=.3)

    def test_carrier_pairing_requires_one_matching_payload_and_tick(self):
        fits = {"A": [(100, -2, 3, .8), (140, 6, 4, 1)]}
        self.assertIsNone(matched_fit(fits, "B", 100))
        self.assertIsNone(matched_fit(fits, "A", 79))
        self.assertIsNone(matched_fit(fits, "A", 120))
        self.assertEqual(matched_fit(fits, "A", 119), dict(offsetHz=-2, fitErrorHz=3, coherence=.8))

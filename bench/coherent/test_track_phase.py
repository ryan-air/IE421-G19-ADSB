"""Boundary and sign checks for the phase weights applied to recorded RX2 IQ."""
import math
import unittest

import numpy as np

from track_phase import CLOCK, RATE, payload_fit, payload_phase, phase_radians
from track_pass import trial_starts


class TrackPhaseTest(unittest.TestCase):
    def test_full_span_keeps_complete_windows_with_decoder_guards(self):
        samples = round(288.58 * RATE)
        self.assertEqual(list(trial_starts(samples)), list(range(24, 96, 6)))
        self.assertEqual(list(trial_starts(samples, True)), list(range(24, 288, 6)))
        self.assertEqual(trial_starts(288 * RATE, True)[-1], 276)

    def test_independent_fits_switch_at_the_first_sample_of_each_second(self):
        row = dict(start=24, phaseFits=[dict(phaseRad=.2, rateRadPerSec=.5),
                                        dict(phaseRad=-1., rateRadPerSec=-.25)])
        samples = np.array([24*RATE-5, 24*RATE, 25*RATE-1, 25*RATE, 26*RATE+1])
        np.testing.assert_allclose(phase_radians(row, samples),
                                   [.2-.5*5/RATE, .2, .7-.5/RATE, -1., -1.25-.25/RATE])

    def test_fixed_phase_uses_the_same_rx2_rotation_as_the_original_checker(self):
        self.assertAlmostEqual(phase_radians(dict(rx2AppliedDeg=-90), np.arange(10)), math.pi/2)

    def test_payload_fit_uses_only_complete_earlier_bursts(self):
        times = [7.5, 8.25, 9.5]
        pilots = [(round(t * CLOCK), .25 * (t - 10) + .3) for t in times]
        fit = payload_fit(pilots, 10)
        self.assertAlmostEqual(fit['phaseRad'], .3)
        self.assertAlmostEqual(fit['rateRadPerSec'], .25)
        excluded = [(round(t * CLOCK), -2.) for t in (6.99, 9.9995, 10., 11.)]
        self.assertEqual(payload_fit(sorted(pilots + excluded), 10), fit)
        self.assertIsNone(payload_fit(pilots[:2], 10))

    def test_payload_reference_requires_the_pattern_on_both_channels(self):
        rng = np.random.default_rng(31)
        bits = rng.integers(0, 2, size=112)
        payload = np.packbits(bits).tobytes().hex()
        start = 20
        bit_time = (np.arange(350) - start) / 2.4 - 8
        index = np.floor(bit_time).astype(int)
        active = (index >= 0) & (index < 112)
        high = (bit_time % 1 < .5) == bits[index.clip(0, 111)]
        pulse = np.asarray(active & high, dtype=float)
        def raw(z):
            return np.column_stack((z.real, z.imag)).astype('<i2')
        a = raw(1400 * pulse)
        b = raw(800 * pulse * np.exp(.7j))
        frame = (start * 5, payload, 0)
        self.assertAlmostEqual(payload_phase([a, b], frame, 0), .7, places=2)
        self.assertIsNone(payload_phase([a, np.zeros_like(b)], frame, 0))

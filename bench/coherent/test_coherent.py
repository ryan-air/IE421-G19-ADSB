"""Deterministic calibration, phase, and event-union checks."""

from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core/scripts"))
from coherent_iq import (WAVELENGTH, aligned, alignment, angles, coherent,
                         differential_frequency, phase_measurement, rotate, union)


class CalibrationTest(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(141)
        self.rate = 2_400_000

    def test_delay_drift_and_step_rejection(self):
        n = 900_000
        t = np.arange(n)
        a = self.rng.standard_normal(n).astype(np.complex64)
        offset, slope = 8.25, 3.0e-6
        phase = 0.8
        b = (np.interp((t - offset) / (1 + slope), t, a.real)
             * np.exp(1j * phase)).astype(np.complex64)
        estimated_delay, estimated_slope, _ = alignment(a, b, 24)
        self.assertAlmostEqual(estimated_delay, offset, delta=0.2)
        self.assertAlmostEqual(estimated_slope, slope, delta=0.3e-6)
        x, y, _ = aligned(a, b, estimated_delay, estimated_slope)
        self.assertGreater(np.corrcoef(x.real, (y * np.exp(-1j * phase)).real)[0, 1], 0.8)
        b[n // 2:] = np.roll(b[n // 2:], 4)
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            alignment(a, b, 24)

    def test_independent_noise_has_no_timing_or_frequency_reference(self):
        a = self.rng.standard_normal(900_000) + 1j * self.rng.standard_normal(900_000)
        b = self.rng.standard_normal(900_000) + 1j * self.rng.standard_normal(900_000)
        with self.assertRaisesRegex(ValueError, "unidentifiable"):
            alignment(a, b, 24)
        with self.assertRaisesRegex(ValueError, "unidentifiable"):
            differential_frequency(a, b, self.rate, 2, 2)

    def test_frequency_uses_burst_slopes_with_different_phases(self):
        t = np.arange(200_000)
        gain = np.tile(np.r_[np.ones(180), np.zeros(320)], 400)
        a = gain * np.exp(2j * np.pi * 71_000 / self.rate * t)
        phases = np.repeat(self.rng.uniform(-np.pi, np.pi, 400), 500)
        b = a * np.exp(1j * phases + 2j * np.pi * 1600 / self.rate * t)
        hz, coherence, _ = differential_frequency(a, b, self.rate, 0.01, 0.01)
        self.assertAlmostEqual(hz, 1600, delta=0.01)
        self.assertGreater(coherence, 0.99)
        rotate(b, self.rate, hz, 0)
        self.assertLess(np.max(abs(b - a * np.exp(1j * phases))), 1e-8)

    def test_gain_and_aoa_geometry(self):
        a = np.ones(288, dtype=complex)
        phase = 2 * np.pi * 0.45 * np.sin(np.deg2rad(-31))
        b = 1.7 * a * np.exp(1j * phase)
        value, confidence, spread, ratio = phase_measurement(a, b, 0.002, 0.002)
        self.assertAlmostEqual(angles(value, 0.45 * WAVELENGTH)[0], -31)
        self.assertGreater(confidence, 0.99)
        self.assertLess(spread, 0.01)
        self.assertAlmostEqual(ratio, 1.7, delta=0.01)
        self.assertEqual(len(angles(value, 1.2 * WAVELENGTH)), 2)
        self.assertEqual(angles(np.pi, 0.2 * WAVELENGTH), [])
        b[len(b) // 2:] *= 1j
        self.assertIsNone(phase_measurement(a, b, 0.002, 0.002))

    def test_snr_control(self):
        n = 200_000
        a, b = [(self.rng.standard_normal(n) + 1j * self.rng.standard_normal(n)) / np.sqrt(2)
                for _ in range(2)]
        phase = 0.7
        for amp in (1.0, 0.4):
            for weight in (1.0, amp):
                signal = coherent(np.ones(1), np.array([amp * np.exp(1j * phase)]), 1, 1, phase, weight)
                output_noise = coherent(a, b, 1, 1, phase, weight)
                snr_gain = 10 * np.log10(np.abs(signal[0]) ** 2 * np.mean(abs(a) ** 2)
                                         / np.mean(abs(output_noise) ** 2))
                expected = 10 * np.log10((1 + amp * weight) ** 2 / (1 + weight ** 2))
                self.assertAlmostEqual(snr_gain, expected, delta=0.05)

    def test_union_preserves_repeated_events_and_baseline_preference(self):
        self.assertEqual(union([(100, "A", 1), (180, "A", 2)],
                               [(105, "A", 5), (106, "A", 6), (130, "A", 7), (105, "B", 8)]),
                         [(100, "A", 1), (105, "B", 8), (130, "A", 7), (180, "A", 2)])


if __name__ == "__main__":
    unittest.main()

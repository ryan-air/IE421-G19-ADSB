#!/usr/bin/env python3
"""Checks for fixed-origin scoring and the physical clock conversion."""

import importlib.util
import math
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location("iq_score", Path(__file__).with_name("iq-score.py"))
iq_score = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(iq_score)


class CaptureClockTest(unittest.TestCase):
    def test_origin_is_fixed_even_when_all_payloads_repeat(self):
        truth = [{"adsb:sample_pos": pos, "adsb:hex": "8D00"} for pos in (10, 60)]
        decoded = [(50, "8D00"), (300, "8D00")]
        pairs = []
        unmatched, timing = iq_score.score_by_time(truth, decoded, 5, offset=0.0, matched_pairs=pairs)
        self.assertEqual(unmatched, [])
        self.assertEqual(timing["matched"], 2)
        self.assertEqual([row["adsb:sample_pos"] for _, row in pairs], [10, 60])

    def test_clock_calibration_and_reordering(self):
        rate, ppm, drift = 2_400_000, 20, -25
        truth, decoded = [], []
        for i, arrival in enumerate((0.01, 1.0, 5.0)):
            pos = rate * arrival * (1 + (ppm + 0.5 * drift * arrival) * 1e-6)
            payload = f"8D{i:02X}"
            truth.append({"adsb:sample_pos": pos, "adsb:hex": payload, "adsb:arrival_s": arrival})
            decoded.append((round(pos * 5), payload))
        decoded = [decoded[0], decoded[2], decoded[1]]
        matches = []
        unmatched, _ = iq_score.score_by_time(truth, decoded, 5, offset=0.0, matched_pairs=matches)
        self.assertFalse(unmatched)
        score = iq_score.capture_clock_metrics(truth, decoded, matches, {
            "core:sample_rate": rate,
            "adsb:receiver": {"ppm": ppm, "sample_clock_drift_ppm_per_s": drift},
        })
        self.assertGreater(score["nominal_timestamp_error"]["abs_p99_ns"], 200_000)
        self.assertLess(score["calibrated_timestamp_error"]["abs_max_ns"], math.ceil(0.5e9 / 12e6))
        self.assertEqual(score["reordered_matches"], 1)
        self.assertEqual(score["backwards_timestamp_steps"], 1)
        self.assertEqual(score["calibrated_adjacent_gap_error"]["count"], 0)

    def test_fixed_origin_does_not_remove_offset(self):
        truth = [{"adsb:sample_pos": 100, "adsb:hex": "8D00"}]
        decoded = [(525, "8D00")]
        self.assertEqual(iq_score.score_by_time(truth, decoded, 5)[0], [])
        self.assertEqual(iq_score.score_by_time(truth, decoded, 5, offset=0.0)[0], ["8D00"])


if __name__ == "__main__":
    unittest.main()

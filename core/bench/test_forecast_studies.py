"""Numerical and causal controls for the two offline forecast experiments."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from maneuver_forecast_study import make_tracks, model_configs, observe, step, transitions
from replay_maneuver_forecasts import NS, advance, windows
from score_carrier_memory import collect_memory
from score_doppler_forecasts import collect


class ForecastControlTests(unittest.TestCase):
    def test_truth_matches_one_step_on_each_leg(self):
        rates = np.array([0., -2., 2.])
        truth = make_tracks(np.random.default_rng(42), rates)
        for time in (10, 25, 43):
            dynamics = transitions(rates if time == 25 else np.zeros(3))
            prediction = (dynamics @ truth[2 * time, :, :, None])[:, :, 0]
            np.testing.assert_allclose(prediction, truth[2 * time + 1], atol=1e-9)

    def test_identical_modes_reduce_to_single_filter(self):
        final = []
        for modes in (1, 3):
            weights = np.ones((1, modes)) / modes
            bank = np.zeros((1, modes, 4)), np.tile(np.eye(4), (1, modes, 1, 1)), weights
            for _ in range(12):
                bank = step(bank, transitions(np.zeros(modes)), np.tile(weights, (modes, 1)))
                bank = observe(bank, np.array([[1., 2.]]), slice(0, 2))
                self.assertGreater(np.linalg.eigvalsh(bank[1]).min(), 0)
            final.append(bank)
        for i in (0, 1):
            np.testing.assert_allclose(final[0][i][:, 0], final[1][i][:, 0], atol=1e-12)

    def test_turn_modes_preserve_total_entry_probability(self):
        for gentle_modes in (False, True):
            _, rates, switching, prior = model_configs(.002, gentle_modes)[1]
            np.testing.assert_allclose(switching.sum(axis=1), 1)
            np.testing.assert_allclose(switching[0, 1:].sum(), .002)
            self.assertAlmostEqual(sum(prior), 1)
            self.assertEqual(len(rates), 5 if gentle_modes else 3)

    def test_fractional_cv_prediction_composes(self):
        bank = np.zeros((1, 1, 4)), np.eye(4)[None, None], np.ones((1, 1))
        direct = advance(bank, (0,), [[1]], 0, NS)
        split = advance(bank, (0,), [[1]], 0, NS // 3)
        split = advance(split, (0,), [[1]], NS // 3, NS)
        for a, b in zip(direct, split):
            np.testing.assert_allclose(a, b, atol=1e-12)

    def test_field_window_withholds_cutoff_and_later_reports(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "clip.jsonl"
            with path.open("w") as stream:
                for t in (0, 19, 20, 23, 25.8, 26.1, 32):
                    row = dict(icao="A", df=17, st="ok", tc=11, t=t, pos=[41., -87., "global"])
                    print(json.dumps(row), file=stream)
            [(_, _, cutoff, history, reference)] = list(windows(path))
            self.assertEqual(cutoff, 20 * NS)
            self.assertEqual([r[0] for r in history], [0, 19 * NS])
            self.assertEqual(reference[0], round(26.1 * NS))

    def test_carrier_reset_and_preupdate_scoring(self):
        rows = [(i, 0 if i < 10 else 100) for i in range(16)] + [(30, 1000)]
        full, aircraft, shared, blocks, rolling = collect_memory({"A": rows})
        self.assertEqual((full, len(rolling), len(shared)), (11, 11, 6))
        self.assertEqual(aircraft, {"A"})
        self.assertEqual(blocks[1][0][2:], (0, 0))
        self.assertEqual(rolling[5][1], 100)
        self.assertAlmostEqual(rolling[-1][1], 50)

    def test_doppler_uses_preceding_burst(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / 'fixture.csv'
            with path.open('w', newline='') as stream:
                out = csv.writer(stream)
                out.writerow('df icao time_s freq_hz clipped coherence sigma_hz range_rate_mps pos_age_s snr_db'.split())
                for time in range(30):
                    frequency = 1000 - 1.09e9 * max(0, time - 1) / 299792458
                    out.writerow([17, 'A', time, frequency, 0, .95, 20, time, 0, 19])
            counts, groups, _, _ = collect(path)
        self.assertEqual((counts['quality'], counts['geometry'], len(groups['all'])), (30, 29, 24))
        for raw_mean, corrected_mean, raw_kf, corrected_kf in groups['all']:
            self.assertGreater(min(raw_mean, raw_kf), 0)
            self.assertLess(max(corrected_mean, corrected_kf), 1e-9)

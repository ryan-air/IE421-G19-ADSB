"""Check the camera fit and input gates without private video or site data."""
import unittest

import numpy as np

from skyline import (CHECK, START_NS, camera_fit, clock_offset, direct_rays,
                     pick_lights, positions_at, project, sightlines)


class SkylineTest(unittest.TestCase):
    def test_video_clock_uses_visible_changes_despite_a_missing_digit(self):
        pts = np.arange(0, 288, 1/30)
        digits = np.floor(pts + .5)
        digits[digits == 10] = 9
        clock = np.tile((digits.astype(int) % 2)[:, None, None], (1, 7, 7))
        host = START_NS + np.rint((pts + 1.36)*1e9).astype(np.int64)
        self.assertAlmostEqual(clock_offset(pts, clock, host), 1.083181825 - .5 + 1/60)
        with self.assertRaisesRegex(ValueError, "time series"):
            clock_offset(pts, clock, host[1:])

    def test_stationary_lights_and_covered_horizon_are_excluded(self):
        crops = np.zeros((24, 10, 30), dtype=np.uint8)
        crops[:, 1, 2] = 170
        crops[5, 3, 4] = 100
        crops[5, 9, 29] = 255
        labels = pick_lights(np.arange(24), crops, (0, 24, 100, 130, 375, 385))
        np.testing.assert_allclose(labels, [[5, 208.5, 1136.5]])

    def test_geometry_uses_fresh_height_and_bracketed_positions(self):
        fixes = np.array([[0, 0, 0, 1000], [4, 0, 0, 1200], [13, 0, 0, 1300],
                          [14, 0, 0, 1300]])
        track = (fixes, np.array([[0, -100], [4, -150]]))
        valid, positions = positions_at(track, np.array([-1, 2, 5, 13.5, 15]))
        np.testing.assert_array_equal(valid, [False, True, False, False, False])
        self.assertEqual(positions[1, 2], 975)
        events = [{"additions": [{"tick": 24_000_000}], "weighted": {"added": [{"tick": 60_000_000}]}}]
        [ray] = direct_rays([0, 0, 50], track, events)
        self.assertEqual(ray["altitudeM"], 297.2)
        self.assertEqual(ray["directM"], 250)
        self.assertEqual(ray["delayUs"], .82)

    def test_projection_excludes_check_aircraft_from_fit(self):
        site = [0, 0, 25]
        params = [218, -.3, -2.5, 2635]
        times = np.arange(20)
        fixes = np.column_stack((times, -.04 + times*.0005, -.01 - times*.002,
                                 1300 + 300*np.sin(times)))
        training = (fixes, np.array([[second, -100] for second in times]))
        _, vectors = sightlines(site, training, times)
        labels = {"training": np.column_stack((times, project(params, vectors))),
                  CHECK: np.zeros((50, 3))}
        recovered = camera_fit(site, {"training": training}, labels, 0)
        np.testing.assert_allclose(recovered, params, atol=1e-6)

"""Synthetic wiring, independent frequency sign and session separation checks."""
import unittest

import numpy as np

from fit_antenna_order import Bursts, analyze, doppler_sign, fit_orders, session, transfer
from fit_pass_array import WAVELENGTH


class AntennaOrderTest(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(421)
        self.vector = np.array([2.3, -3.15, .32])
        self.site = dict(inputs=["a", "b"], rx1=[0, 0, 0], baroToEllipsoidOffsetM=0)

    def observations(self, keys):
        ids = np.repeat(list(keys), 10)
        u = self.rng.normal(size=(len(ids), 3))
        u[:, 2] = abs(u[:, 2]) / 2
        u /= np.linalg.norm(u, axis=1)[:, None]
        # RX2 minus RX1 received phase is positive for a shorter path to RX2.
        distance = 50000 * u
        path_difference = np.linalg.norm(distance, axis=1) - np.linalg.norm(distance-self.vector, axis=1)
        phase = np.angle(np.exp(1j * (2*np.pi * path_difference / WAVELENGTH - 2.4)))
        return Bursts(ids, u, phase)

    def test_alias_search_and_unseen_aircraft(self):
        train = self.observations(range(24))
        test = self.observations(range(19, 40))
        test.phase[test.ids < 24] += np.pi
        result = transfer(train, test, 335)
        self.assertEqual(result["testAircraft"], 16)
        self.assertEqual(result["testBursts"], 160)
        self.assertEqual(result["bestTrainingOrder"], "BtoA")
        models = result["models"]
        np.testing.assert_allclose(models["BtoA"]["enuM"], self.vector, atol=.001)
        self.assertLess(models["BtoA"]["medianOfAircraftDeg"], .5)
        for name in ["AtoB", "constant", "reversed"]:
            self.assertGreater(models[name]["medianOfAircraftDeg"], 40)
        self.assertEqual([row["order"] for row in result["leaveQuarterOut"]], ["BtoA"]*4)

    def test_reversing_phase_reverses_order(self):
        train = self.observations(range(20))
        train.phase *= -1
        fits, best = fit_orders(train, 335)
        self.assertEqual(best, "AtoB")
        np.testing.assert_allclose(fits[best], -self.vector, atol=.001)

    def test_aircraft_weight_and_invalid_splits(self):
        train = Bursts(np.array([1, 1, 1, 2]), np.ones((4, 3)), np.zeros(4))
        np.testing.assert_allclose(abs(train.phasors()), [1/6, 1/6, 1/6, .5])
        with self.assertRaisesRegex(ValueError, "no unseen"):
            transfer(train, train, 335)
        with self.assertRaisesRegex(ValueError, "diversity"):
            fit_orders(train, 335)
        with self.assertRaisesRegex(ValueError, "ordered reference"):
            analyze(dict(inputs=["b", "a"]), [], self.site, 335)
        with self.assertRaisesRegex(ValueError, "reused"):
            session([dict(inputs=["b", "c"])], self.site, {"a", "b"})

    def test_carrier_sign_independent_of_constant_frequency_bias(self):
        # A flyby with opposing IQ polarity on the two simulated inputs.
        track = dict(fixes=[], events=[])
        for t in range(101):
            x = 180 * (t - 50)
            speed = 180 * x / np.hypot(x, 2000)
            track["fixes"].append([t, .018, x / 111320, 0])
            track["events"].append(dict(tick=t, carriers=[
                dict(coherence=.99, offsetHz=12345 - speed/WAVELENGTH),
                dict(coherence=.99, offsetHz=900 + speed/WAVELENGTH)]))
        pair = dict(clockHz=1, tracks={"a": track})
        first, second = doppler_sign(pair, self.site)
        self.assertAlmostEqual(first["medianRatio"], 1, delta=.01)
        self.assertAlmostEqual(second["medianRatio"], -1, delta=.01)
        track["fixes"] = [track["fixes"][0], track["fixes"][-1]]
        self.assertEqual(doppler_sign(pair, self.site)[0]["aircraft"], 0)

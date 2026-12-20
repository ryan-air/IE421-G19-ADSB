"""Causality, phase convention and counting rules for the skipped-window replay."""
import unittest

import numpy as np

from recover_geometry import (CLOCK, MATCH, RATE, candidates, combine, group_candidates,
                              intervals, predict, rotate, summarize)
from track_pass import coherent
from track_phase import phase_radians


class GeometryTest(unittest.TestCase):
    def test_prediction_rejects_future_and_stale_fixes(self):
        model = dict(offsetDeg=45, enuM=[1., 0., 0.])
        times = np.array([5., 7., 9.9995, 10., 11.])
        xyz = np.array([[0., t-10, 100.] for t in times])
        xyz[2:, 0] = 10000.
        fit = predict(times, xyz, 10, model)
        self.assertAlmostEqual(fit["phaseRad"], np.pi/4)
        self.assertEqual(fit["rateRadPerSec"], 0.)
        self.assertEqual(fit["lastFix"], 7.)
        self.assertIsNone(predict(times, xyz, 17, model))
        self.assertIsNone(predict(times, xyz, 5, model))
        hold = predict(times[-1:], xyz[-1:], 16, model)
        self.assertEqual(hold["lastFix"], 11.)
        self.assertEqual(hold["rateRadPerSec"], 0.)

    def test_gaps_split_intervals_and_scored_windows_stay_out(self):
        track = dict(fixes=[[19.2, .03, .01, 1000], [27.2, .04, .02, 1000]], trials=[
            dict(start=24, end=30, union=3, status="insufficient phase calibration"),
            dict(start=30, end=36, union=5, status="scored"),
            dict(start=36, end=42, union=0, status="insufficient phase calibration")])
        rows = list(intervals(track, dict(rx1=[0,0,0], baroToEllipsoidOffsetM=0),
                              dict(offsetDeg=0, enuM=[2., -3., .2])))
        self.assertEqual([r["start"] for r in rows], [24,36])
        self.assertEqual([(s["start"], s["end"]) for s in rows[0]["spans"]], [(24,25), (28,30)])
        self.assertFalse(rows[1]["spans"])

    def test_rotation_matches_existing_beam_and_control(self):
        rng = np.random.default_rng(421)
        a, b = rng.standard_normal((2, 4096, 2)).astype("<f4").view("<c8").reshape(2, -1)
        floors = (1.5, 2.)
        span = dict(start=1, phaseFits=[dict(phaseRad=.7, rateRadPerSec=.3),
                                       dict(phaseRad=-1., rateRadPerSec=.1)])
        first = 2*RATE - 1000
        x, y = rotate(a, b, first, floors, span)
        phase = phase_radians(span, first + np.arange(len(a)))
        for weight in (1., .25, 16.):
            for sign in (1, -1):
                expected = .01 * coherent(a, b, *floors, phase + (sign < 0)*np.pi, weight)
                np.testing.assert_allclose(combine(x, y, sign*weight), expected, atol=1e-8)

    def test_retimed_copies_weight_overlap_and_single_veto(self):
        tick = 24 * CLOCK
        hits = [(tick, "old"), (tick+2*MATCH, "new"), (tick+4*MATCH, "single")]
        found = dict(rx1=[], rx2=[hits[-1]], magnitude=[hits[1]],
                     **{"1:1":hits, "4:1":[(tick+2*MATCH+1, "new")], "flip1:1":[hits[1]]})
        rows = candidates([dict(start=24,spans=[dict(start=24, found=found)])],
                          [(tick-MATCH, "old", 0)], dict(tracks={}))
        self.assertEqual(len(rows), 4)
        for r in rows:
            r.update(matlab=dict(beam=True, rx1=False, rx2=False), rtl=False)
        groups = group_candidates(rows)
        self.assertEqual(len(groups), 2)
        self.assertTrue(groups[1]["single"])
        self.assertEqual(summarize([], groups)["geometry"]["confirmed"], 1)
        self.assertEqual(summarize([], groups)["opposite"]["confirmed"], 1)
        rows[0]["matlab"]["rx2"] = True
        result = summarize([], group_candidates(rows))
        self.assertEqual(result["geometry"]["matlabBeam"], 2)
        self.assertEqual(result["geometry"]["confirmed"], 0)
        self.assertEqual(result["opposite"]["confirmed"], 0)

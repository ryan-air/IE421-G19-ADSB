import unittest
from anchor_motion import motion, SECOND


class Motion(unittest.TestCase):
    def test_course_and_partial_interval(self):
        p = (0,0,0)
        q = (2*SECOND,0,0)
        self.assertAlmostEqual(motion(p,q,[(-SECOND,100,0),(SECOND,100,180)])['residual_m'],0)
        self.assertAlmostEqual(motion(p,q,[(-SECOND,90,90)])['residual_m'],92.6)

    def test_gaps(self):
        for velocity in ([],[(1,100,0)],[(-SECOND-1,100,0)]):
            self.assertNotIn('residual_m',motion((0,0,0),(2*SECOND,0,0),velocity))

    def test_dateline(self):
        self.assertAlmostEqual(motion((0,0,179.999),(SECOND,0,-179.999),[])['distance_m'],222.39,2)

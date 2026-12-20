import unittest
from surface_reversal import detour, SECOND


class Detour(unittest.TestCase):
    def test_direct_and_reverse(self):
        a,b = (0,0,0),(SECOND,0,.001)
        self.assertAlmostEqual(detour(a,b,(2*SECOND,0,.002),1),0,5)
        self.assertAlmostEqual(detour(a,b,(2*SECOND,0,0),1),111.195,2)

    def test_censor(self):
        self.assertIsNone(detour((0,0,0),(0,0,0),(1,0,0),1))
        self.assertIsNone(detour((0,0,0),(1,0,0),(SECOND+2,0,0),1))

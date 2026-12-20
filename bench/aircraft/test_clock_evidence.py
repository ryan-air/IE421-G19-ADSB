import unittest

from raw_clock import peak_times
from raw_clock import excess, scan
from velocity_clock import integrate, vector


class Timing(unittest.TestCase):
    def test_direct_velocity(self):
        msg = bytes.fromhex('8D485020994409940838175B284F')
        x,y = vector(msg)
        self.assertAlmostEqual(x,-8*1852/3600)
        self.assertAlmostEqual(y,-159*1852/3600)
        self.assertIsNone(vector(msg[:6]+bytes(8)))
        self.assertIsNone(vector(msg[:7]))

    def test_linear_integral(self):
        s = [(0,0,0),(2000,20,-20),(6000,30,0)]
        self.assertEqual(integrate(s,500,1500),(10,-10))
        self.assertIsNone(integrate(s,0,6000))
        self.assertIsNone(integrate(s,-1,1000))

    def test_cpr_wrap(self):
        self.assertEqual(excess(131071,2,0,100,1),excess(4,7,0,100,1))
        self.assertEqual(excess(2,131071,1,-100,1),excess(4,7,1,100,1))

    def test_excludes_target_fold(self):
        rows = [(bytes([4*i]),0,1,1) for i in range(6)]
        self.assertFalse(scan(rows[:1]*8)['peaks'])
        self.assertEqual(peak_times(rows), {0:[],1:[0],2:[0],3:[0]})

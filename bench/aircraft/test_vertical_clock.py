import unittest

from vertical_clock import intervals, pressure, rate, summary


def position(n):
    ac = (n&15) | 16 | ((n>>4)<<5)
    return bytes([136,0,0,1,88,ac>>4,(ac&15)<<4])+bytes(7)


def velocity(sign=0,baro=16):
    return bytes([136,0,0,1,153,0,0,0,baro|sign,124])+bytes(4)


class Pressure(unittest.TestCase):
    def test_fields(self):
        self.assertEqual(pressure(position(40)),0)
        self.assertEqual(pressure(position(2047)),50175)
        self.assertIsNone(pressure(velocity()))
        self.assertEqual(rate(velocity(8)),-1920)
        self.assertIsNone(rate(velocity(baro=0)))

    def test_signed_displacement(self):
        for sign,delta in [(0,8),(8,-8)]:
            rows = [(t*12000000,51,b'X'+m) for t in (0,1,2,3,5)
                    for m in [velocity(sign),position(60+(delta if t==5 else 0))]]
            self.assertEqual(next(intervals(rows))[-1],1.25)

    def test_fold_and_buffer(self):
        result = summary([(b'a',0,1,2),(b'b',0,1,2),(b'a',2,4,0)],
                         {1:[1],2:[]})
        self.assertEqual(set(result),{'buffer','other','cross'})

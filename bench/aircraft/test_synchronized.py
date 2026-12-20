import unittest
from synchronized import paired, compare


def row(t):
    return dict(now=t, icao='ABCDEF', group='a', gaps={})


class TestOrigins(unittest.TestCase):
    def test_symmetric_both_clocks(self):
        a = list(map(row,[0,10000,11000]))
        b = list(map(row,[.004,10000,11000]))
        self.assertEqual(list(paired(a,b)),[(a[0],b[0]),(a[2],b[2])])
        self.assertEqual(list(paired(b,a)),[(b[0],a[0]),(b[2],a[2])])

    def test_no_label_selection(self):
        a = [row(0), dict(row(100),turn=True)]
        b = [row(.005), dict(row(100),turn=True)]
        self.assertEqual(compare(a,b)['labeled'],0)

    def test_missing_and_ambiguous(self):
        with self.assertRaises(ValueError):
            compare([row(0)],[row(.006)])
        with self.assertRaises(ValueError):
            compare([row(0),row(.009)],[row(.004)])

    def test_delay_from_first_common(self):
        a = list(map(row,[0,3000,4000,14000]))
        b = a[1:]
        self.assertEqual(list(paired(a,b,1000)),list(zip(a[2:],b[1:])))
        with self.assertRaises(ValueError):
            list(paired(a,b,10000))

import unittest
from shift_check import view


class Checks(unittest.TestCase):
    def test_new_subset(self):
        rows = [dict(icao=k,group='ORD',gaps={'60':[60,1,2,1,2]}) for k in ['a','b','a']]
        d = view(rows,{'a'})
        self.assertEqual(d['new']['n'],1)
        self.assertEqual(d['all']['n'],3)
        self.assertEqual(d['all']['delta']['delta'],-1)

import unittest
from agreement_bounds import audit, bounds


class TestBounds(unittest.TestCase):
    def test_integer_boundary(self):
        self.assertTrue(bounds(999,1000,999,999)['passed'])
        self.assertFalse(bounds(999,998,998,998)['feasible_by_counts'])
        self.assertEqual(bounds(1001,1001,1001,1000)['required'],1000)

    def test_partition(self):
        for a in range(1,10):
            for b in range(1,10):
                for m in range(min(a,b)+1):
                    for p in range(m+1):
                        d = bounds(a,b,m,p)
                        for key in ('tracker','sbs'):
                            row = d[key]
                            self.assertEqual(row['total']-p, row['count_loss']+
                                             row['spatial_loss']+row['assignment_loss'])

    def test_invalid(self):
        for args in [(0,1,0,0),(1,1,2,1),(1,2,1,2),(1,2,0,-1),(1.,1,1,1)]:
            with self.assertRaises(ValueError):
                bounds(*args)
        with self.assertRaises(ValueError):
            audit(dict(primary_matches=1,primary_positions=1,sbs_only=0),
                  dict(tracker=dict(total=1,matches=1),sbs=dict(total=2,matches=1)))

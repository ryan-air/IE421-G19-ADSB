import unittest
from surface_path import classify


class Surface(unittest.TestCase):
    def test_missing_is_not_blank(self):
        self.assertEqual(classify([('REJECT',9,11)]),'no_output_trace')
        self.assertEqual(classify([('OUTPUT',0,0)]*2),'ambiguous')

    def test_rejection_and_output(self):
        self.assertEqual(classify([('REJECT',9,11),('OUTPUT',0,0)]),'blank_rejected_9_vs_11')
        self.assertEqual(classify([('GLOBAL',0,9),('OUTPUT',1,0)]),'populated')
        self.assertEqual(classify([('GLOBAL',-2,9),('OUTPUT',0,0)]),'blank_global_-2_prior_9')

    def test_speed_evidence(self):
        trace = [('GLOBAL',-2,9),('SPEED',9,9),('OUTPUT',0,0)]
        self.assertEqual(classify(trace),'speed_no_limit')
        for x,y,label in [(100,99,'speed_exceeds_limit'),(100,100,'speed_other'),
                          (2100000000,50,'speed_unmeasured')]:
            self.assertEqual(classify(trace+[('LIMIT',x,y)]),label)

    def test_reset_requires_explicit_probe(self):
        trace = [('INPUT',9,9),('LIMIT',120,100),('SPEED',9,9),('GLOBAL',-2,9),
                 ('RESEED',0,0),('INPUT',9,0),('OUTPUT',0,0)]
        self.assertEqual(classify(trace),'speed_exceeds_limit_reseed')
        self.assertEqual(classify(trace[:4]+trace[5:]),'ambiguous')
        for i,replacement in [(1,('LIMIT',100,100)),(3,('GLOBAL',0,9)),
                              (4,('RESEED',9,0)),(5,('INPUT',11,0)),(6,('OUTPUT',1,0))]:
            with self.subTest(i=i):
                changed = trace.copy()
                changed[i] = replacement
                self.assertEqual(classify(changed),'ambiguous')

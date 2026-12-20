import unittest
from joint_reports import account


class Allocation(unittest.TestCase):
    def test_no_reuse_or_displacement(self):
        r = account([(0,0,0)], [(0,0,0,'2')], [0,0])
        self.assertEqual((r['matched_populated'],r['matched_blank']),(1,0))

    def test_augment_and_preserve_duplicate_reports(self):
        r = account([(0,0,0),(1,0,0)], [(1,0,0,'2')], [0,0])
        self.assertEqual((r['matched_populated'],r['matched_blank']),(1,1))
        self.assertEqual(r['blanks'],2)

    def test_inclusive_delay(self):
        for width in (100000000,1000000000):
            for delay in (-1,0,width,width+1):
                filled = width==1000000000
                r = account([(0,0,0)], [(delay,0,0,'2')] if filled else [],
                            [] if filled else [delay])
                self.assertEqual(r['unmatched_fixes'],int(delay<0 or delay>width))

    def test_competing_occurrences_and_isolation(self):
        r = account([(0,0,0),(0,0,0),(100,1,1)], [], [0])
        self.assertEqual((r['isolated'],r['exchangeable'],r['unmatched_fixes']),(1,2,2))

    def test_delay_context_never_changes_eligibility(self):
        output = []
        r = account([(10,0,0)], [(9,0,0,'3')], [100000011], output)
        self.assertEqual(r['isolated'],1)
        self.assertEqual(output,[dict(nearest_blank_ns=100000001,
                                      nearest_populated_ns=-1, nearest_similar_ns=-1)])

    def test_unreported_gnss(self):
        output = []
        account([(10,0,0,17,22,'local')], [], [], output)
        self.assertEqual((output[0]['df'],output[0]['tc'],output[0]['method']),(17,22,'local'))

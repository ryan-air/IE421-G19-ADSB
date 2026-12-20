import unittest
from transition_context import segments


class Transition(unittest.TestCase):
    def test_truncation_and_anchor(self):
        rows = [(0,11,'local',True),(1,7,'local',False),(2,8,'global',True),
                (3,11,'local',True),(4,11,'local',False),(5,11,'global',False),
                (6,11,'local',True)]
        self.assertEqual(list(segments(rows)),[(None,[(0,True)],None),
                         (2,[(3,True),(4,False)],5),(None,[(6,True)],None)])

    def test_no_pending(self):
        self.assertEqual(list(segments([(1,7,'local',False),(2,11,'global',False)])),[])

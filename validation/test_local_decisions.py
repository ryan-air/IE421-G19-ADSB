import unittest
from local_decisions import decision, summarize


class Decisions(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(decision(-1,1,599999,666720,1),'other_failure')
        self.assertEqual(decision(-1,1,600000,666720,1),'neither_reference')
        self.assertEqual(decision(-1,0,1,666719,1),'other_failure')
        self.assertEqual(decision(-2,0,1,833400,1),'implausible')

    def test_unambiguous_join(self):
        records = [(1,2,0,0,0,b'x')]
        trace = ['LOCAL 2 -1 0 42 833400 1']
        for a,b,key in [(1,1,'neither_reference'),(2,1,'ambiguous_or_missing_input'),
                        (1,0,'ambiguous_or_missing_trace'),(1,2,'ambiguous_or_missing_trace')]:
            out = summarize({(1,'78')},records*a,trace*b)
            self.assertEqual(out['outcomes'],{key:1})

    def test_group_controls(self):
        records = [(1,2,0,0,0,b'x'),(2,3,0,0,0,b'y')]
        groups = {(1,'78'):'case',(2,'79'):'control'}
        trace = ['LOCAL 2 -1 0 42 833400 1','LOCAL 3 1 1 42 833400 1']
        d = summarize(groups,records,trace,groups)
        self.assertEqual(d['case']['outcomes'],{'neither_reference':1})
        self.assertEqual(d['control']['outcomes'],{'aircraft':1})

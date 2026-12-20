import unittest

from isolated_context import context


class Neighbors(unittest.TestCase):
    def test_all_reports_compete(self):
        self.assertEqual(context([5],[5,6],['blank','populated'],5),'multiple_reports')
        self.assertEqual(context([5,5],[5],['blank'],5),'multiple_inputs')
        self.assertEqual(context([5],[5],['blank'],5),'blank_nonnegative')
        self.assertEqual(context([5],[4],['populated'],5,1),'populated_early')
        self.assertEqual(context([5],[3],['populated'],5,1),'missing')

    def test_disjoint_blank_reports(self):
        from isolated_context import causal_count
        self.assertEqual(causal_count([0,1,2],['blank','blank','populated'],[1,1]),1)
        self.assertEqual(causal_count([1,1],['blank','blank'],[1,1]),2)
        self.assertEqual(causal_count([100000001],['blank'],[0]),0)

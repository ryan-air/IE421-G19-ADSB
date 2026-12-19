import unittest

from merge_beam_weights import compare_window, summarize


def detection(tick, *, rx1=False, equal=False, heavy=True, verified=False):
    return dict(tick=tick, payload='8DA082AC584FB3BAB490D829CBA6', rx1=rx1, rx2=False,
                equal=equal, rx1Heavy=heavy, rx2Heavy=False, matlab={'rx1Heavy': verified})


class WeightComparisonTest(unittest.TestCase):
    def test_repeated_payloads_and_independent_confirmation(self):
        a = [detection(100,rx1=True), detection(4000,equal=True), detection(8000), detection(12000)]
        b = [detection(100,rx1=True), detection(4000,equal=True), detection(8006,verified=True)]
        summary = summarize(compare_window([{'events':a}, {'events':b}], [16,64]))
        self.assertEqual((summary['count'],summary['missed'],summary['unconfirmed']), (3,0,1))
        self.assertEqual(summary['restored'][0]['tick'],100)
        self.assertEqual((summary['added'][0]['tick'],summary['added'][0]['matlabPaths']), (8000,['64:1']))

    def test_refuses_ambiguous_payload_pair(self):
        a = [detection(100),detection(3400)]
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            compare_window([{'events':a}, {'events':[detection(1800)]}], [16,64])

import unittest
from score_outage import contrast, detect, score


class OutageTest(unittest.TestCase):
    def test_unequal_address_counts(self):
        self.assertEqual(contrast([1, 1, -1], ['a','a','b']), {'n':2, 'delta':0})

    def test_missing_target_is_not_negative(self):
        r = detect([dict(posRate=0, direct=None, intent=None, turn=True), {}])
        self.assertEqual(r['labeled'], 1)
        self.assertIsNone(r['position']['precision'])
        self.assertEqual(r['velocity']['fn'], 1)

    def test_quality_and_detector_ablation(self):
        rows = [dict(posRate=0, direct=-1, intent=None, turn=True),
                dict(posRate=0, direct=0, intent=True, turn=False)]
        r = detect(rows)
        self.assertEqual(r['velocity']['f1'], 1)
        self.assertEqual(r['combined']['fp'], 1)
        self.assertEqual(r['position']['recall'], 0)

    def test_invalid_distance(self):
        with self.assertRaises(ValueError):
            score([dict(icao='a', id='b', gaps={'1':[1, 2, -3, 4, 5]})])


class MissingCourse(unittest.TestCase):
    def test_no_heading_stays_in_denominator(self):
        from paired_turns import counts
        row = dict(posRate=None, direct=2, intent=None, turn=True)
        result = detect([row])
        self.assertEqual(result['missing_rate'], 1)
        self.assertEqual(result['position']['fn'], 1)
        self.assertEqual(result['velocity']['tp'], 1)
        self.assertEqual(counts(row).tolist(), [[0,1],[1,2],[1,2]])

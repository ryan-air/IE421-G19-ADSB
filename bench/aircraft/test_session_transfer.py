import unittest

from session_transfer import calibration, holdout, study, HALF, DAY5


class Sessions(unittest.TestCase):
    def test_clock_partition(self):
        cases = [{'now': DAY5+t} for t in (0, HALF-1, HALF)]
        self.assertEqual(list(calibration(cases)), [{'now':0}, {'now':HALF-1}])
        self.assertEqual(list(holdout([{'now':0}])), [{'now':HALF}])
        self.assertEqual(cases[0]['now'], DAY5)
        for t in (-1, HALF):
            with self.assertRaises(ValueError):
                list(holdout([{'now':t}]))

    def test_reject_reuse(self):
        with self.assertRaisesRegex(ValueError, 'shared flight'):
            study([{'id':'same'}],[{'id':'same'}])

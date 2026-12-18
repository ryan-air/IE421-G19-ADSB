import unittest

from sbs_context import classify


class EmptyReportContext(unittest.TestCase):
    def test_inclusive_boundary(self):
        self.assertEqual(classify([100], [90], 100, 10), 'unique_empty')
        self.assertEqual(classify([100], [111], 100, 10), 'none')

    def test_ambiguous_either_way(self):
        self.assertEqual(classify([99, 100], [100], 100, 10), 'competing_frames')
        self.assertEqual(classify([100], [99, 99], 100, 10), 'multiple_empty')
        self.assertEqual(classify([100, 100], [99], 100, 10), 'competing_frames')

    def test_cannot_reuse_row_for_a_different_frame(self):
        self.assertEqual(classify([97], [100], 102, 10), 'competing_frames')

    def test_two_sided_interpolation(self):
        from sbs_context import bracket_error
        rows = [(0, 41, -88), (5, 80, 100), (10, 41, -86)]
        times = [0, 5, 10]
        self.assertEqual(bracket_error(rows, times, 5, 41, -87, 5), 0)
        self.assertIsNone(bracket_error(rows, times, 5, 41, -87, 4))
        self.assertIsNone(bracket_error(rows, times, 0, 41, -88, 10))
        self.assertAlmostEqual(bracket_error(rows, times, 5, 42, -87, 5), 111195)

    def test_populated_report_is_never_reallocated(self):
        from sbs_context import context
        key = ('000001', '2')
        extra = [(key, 1, 7, 41, -87, 'global')]
        rows = {key: [(2, 41, -87, '2')]}
        result = context(extra, {key: [1, 2]}, {key: []}, rows)
        self.assertEqual(result['populated_100ms'], {'same_competing': 1})
        self.assertEqual(result['bracket_10s']['surface_global']['bracketed'], 0)

    def test_reverse_order_does_not_reuse_future_reports(self):
        from sbs_context import reverse_match, lag_stats
        key = ('000001', '2')
        early = (key, 0, 7, 41, -87, 'global')
        late = (key, 900000000, 7, 41, -87, 'global')
        rows = {key: [(920000000, 41, -87, '2')]}
        extra, lags = reverse_match({key: [early, late]}, rows)
        self.assertEqual(extra, [early])
        self.assertEqual(lag_stats(lags)['mean_absolute_ms'], 20)
        self.assertIsNone(lag_stats([])['p95_absolute_ms'])

    def test_causal_matching_respects_clock_and_uniqueness(self):
        from sbs_context import reverse_match
        key = ('000001', '2')
        early = (key, 0, 7, 41, -87, 'global')
        future = (key, 1000000001, 7, 41, -87, 'global')
        rows = {key: [(1000000000, 41, -87, '2')]*2}
        extra, lags = reverse_match({key: [early, future]}, rows, causal=True)
        self.assertEqual(lags, [1000000000])
        self.assertEqual(extra, [future])
        with self.assertRaises(ValueError):
            reverse_match({key: [future, early]}, rows, causal=True)

    def test_latest_first_reserves_scarce_later_candidate(self):
        from sbs_context import reverse_match
        key = ('000001', '2')
        fixes = {key: [(key, t, 7, 41, -87, 'global') for t in (0, 900000000)]}
        rows = {key: [(t, 41, -87, '2') for t in (950000000, 1100000000)]}
        self.assertEqual(len(reverse_match(fixes, rows, causal=True)[1]), 1)
        extra, lags = reverse_match(fixes, rows, causal=True, latest_first=True)
        self.assertEqual(extra, [])
        self.assertEqual(lags, [200000000, 950000000])

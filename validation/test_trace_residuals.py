import unittest

from trace_residuals import trace


class TraceTest(unittest.TestCase):
    def test_later_changed_fix_takes_second_report(self):
        # Original coordinate-only matching consumes the first row for t=3.
        # Timed matching assigns the earlier unchanged fix at t=2 to it.
        s = 10**9
        rows = [(2*s, 0, 0, '2'), (3*s, 0, 0, '2')]
        updates = [(0, 0, 0), (3*s, 0, 0)]
        # First fix is airborne, hence ineligible for the timed surface pool.
        fixes = [(0, 0, 0, '3'), (2*s, 0, 0, '2'), (3*s, 0, 0, '2')]
        # Give the first emitted fix its own airborne report.
        rows.insert(0, (0, 0, 0, '3'))
        result = trace(rows, updates, fixes)
        self.assertEqual(result['primary_sbs_only'], 1)
        self.assertEqual(result['reassigned_unchanged'], 1)

    def test_equal_rows_are_distinct(self):
        rows = [(1, 0, 0, '2')]*3
        r = trace(rows, [(1, 0, 0)], [(1, 0, 0, '2')]*2)
        self.assertEqual(r['direct_unchanged'], 1)
        self.assertEqual(r['direct_unmatched'], 1)

    def test_missing_update_is_not_unchanged(self):
        r = trace([(1, 0, 0, '3')], [], [(1, 0, 0, '3')])
        self.assertEqual(r['direct_unexplained'], 1)

    def test_mismatched_type_and_stale_timestamp(self):
        for fix in [(1, 0, 0, '3'), (10**9+2, 0, 0, '2')]:
            r = trace([(1, 0, 0, '2')], [], [fix])
            self.assertEqual(r['direct_unmatched'], 1)
            self.assertEqual(r['extra_fix'], 1)


class ReplayConditions(unittest.TestCase):
    def test_reject_ineligible_runs_before_matching(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from trace_residuals import audit

        with TemporaryDirectory() as d:
            for speed, sent in [(2, 2), (1, 1), (1, 0)]:
                meta = dict(speed=speed, sent=sent, records=2)
                (Path(d)/'feed.json').write_text(json.dumps(meta))
                with self.assertRaisesRegex(ValueError, 'fully sent'):
                    audit(Path(d))

import unittest
from first_proxy import analyze
from test_maneuver_episodes import sample


class First(unittest.TestCase):
    def test_missing_and_persistence(self):
        rows = [sample(0,turn=True),sample(1),sample(2,turn=True),
                sample(3,turn=False),sample(3003,turn=True),sample(6004,turn=True)]
        d = analyze(rows)
        self.assertEqual(d['support'],dict(total=4,left_censored=3))
        self.assertEqual(d['rules'][2],dict(active=1,already_active=1))
        self.assertEqual(d['added_at_start']['delta'],1)

    def test_censored_only(self):
        self.assertIsNone(analyze([sample(0,turn=True)])['added_at_start'])

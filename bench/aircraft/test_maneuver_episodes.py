import unittest
from maneuver_episodes import evaluate


def sample(t, intent=True, **kwargs):
    return dict(id='f',icao='abc',now=t,intent=intent,posRate=0,direct=None,**kwargs)


class Episodes(unittest.TestCase):
    def test_missing_truth_breaks_episode_but_not_alert(self):
        d = evaluate([sample(0,turn=True),sample(1),sample(2,turn=True)])
        self.assertEqual(d['episodes'],2)
        self.assertEqual(d['rules']['combined'],dict(positive_onsets=1,covered=2))

    def test_gap_and_negative_onset(self):
        d = evaluate([sample(0,turn=False),sample(3000,turn=True),sample(6001)])
        self.assertEqual(d['rules']['combined'],dict(negative_onsets=1,covered=1,unknown_onsets=1))

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            evaluate([sample(1),sample(1)])

    def test_holdout_buffers_and_sum(self):
        from episode_holdout import summarize
        from session_transfer import DAY5, HALF
        t = DAY5+HALF+60000
        rows = [sample(t-1),sample(t,turn=True),sample(t+HALF-78000),
                dict(sample(t,turn=True),id='g')]
        d = summarize(rows)
        self.assertEqual(d['positive_addresses'],1)
        self.assertEqual(d['by_gap'][3000]['origins'],2)
        self.assertEqual(d['by_gap'][3000]['rules']['combined']['covered'],2)
        with self.assertRaises(ValueError):
            summarize(rows+[rows[1]])

import unittest

from paired_turns import evaluate


def row(i=0, rate=1, **kwargs):
    return dict(icao=str(i), id=str(i), now=i, direct=rate, posRate=0,
                intent=None, gaps={'60': [7, 6, 4, 3, 8]}, **kwargs)


class TurnTest(unittest.TestCase):
    def test_limits(self):
        rows = [row(i, v) for i, v in enumerate([0, 1, -6, 6.1, None])]
        s = evaluate(rows, 0)
        self.assertEqual(s['active']['60']['n'], 2)
        self.assertEqual(s['active']['60']['vs_gateway']['delta'], -1)
        self.assertEqual(s['all']['labeled'], 0)

    def test_undefined(self):
        rows = [row(i, None, turn=False) for i in range(10)]
        s = evaluate(rows, 0)['all']
        self.assertEqual(s['f1'], [None] * 3)
        self.assertEqual(s['intent_gain'], {'undefined': 1000})

    def test_positive(self):
        rows = [row(i, turn=True) for i in range(10)]
        s = evaluate(rows, 0)['all']
        self.assertEqual(s['f1'], [0, 1, 1])
        self.assertEqual(s['velocity_gain']['ci95'], [1, 1])

    def test_boundaries(self):
        for rows in [[], [row(), row()], [row(-1)], [row(86400000)]]:
            with self.assertRaises(ValueError):
                evaluate(rows, 0)
        self.assertEqual(evaluate([row(14400000)], 0)['four_hour'][1]['origins'], 1)

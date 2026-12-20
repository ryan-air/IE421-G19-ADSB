import json
import unittest

from score_tangent import score


class Pairing(unittest.TestCase):
    def test_gate_pairing_and_errors(self):
        row = dict(id='flight', now=1, icao='ABCDEF', group='arrival',
                   direct=-1, posRate=0, gaps={'1':[0, 1, 2, 3, 4]})
        a = json.dumps(row)
        b = json.dumps(dict(row, tangent={'1':2}))
        self.assertEqual(score([a],[b])['groups']['direct']['1']['paired']['delta'], -1)
        for left, right in [([],[]), ([a],[]), ([a,a],[b,b]), ([a],[b.replace('arrival','climb')]),
                            ([a],[json.dumps(dict(row, tangent={}))]),
                            ([a],[json.dumps(dict(row, tangent={'1':-1}))])]:
            with self.assertRaises(ValueError):
                score(left, right)
        row['direct'] = None
        with self.assertRaises(ValueError):
            score([json.dumps(row)], [json.dumps(dict(row, tangent={'1':2}))])

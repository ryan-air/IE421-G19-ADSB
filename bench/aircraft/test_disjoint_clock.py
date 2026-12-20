import itertools
import unittest
from unittest.mock import patch

from disjoint_clock import SECOND, FILE, count, control, series


class Disjoint(unittest.TestCase):
    def test_exhaustive(self):
        sequences = [tuple(i*SECOND for i in range(5) if mask>>i & 1) for mask in range(32)]
        for a,b in itertools.product(sequences,repeat=2):
            optimum = max(k for k in range(min(len(a),len(b))+1)
                          if any(all(abs(x-y)<=SECOND for x,y in zip(u,v))
                                 for u in itertools.combinations(a,k)
                                 for v in itertools.combinations(b,k)))
            self.assertEqual(count(a,b),optimum)

    def test_internal_edges(self):
        r = control([0,FILE-SECOND],[FILE+SECOND],2*FILE)
        self.assertEqual(r['boundary'],[1,1])
        self.assertEqual(r['matched'],0)
        with self.assertRaises(ValueError):
            control([0,0],[],FILE)

    def test_no_address_pooling(self):
        rows = [(bytes([i]),0.,1.,2.) for i in range(9)]
        with patch('disjoint_clock.observations',return_value=rows):
            self.assertEqual(series(None),[[0],[]])

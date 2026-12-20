import itertools
import unittest

from identifiability import bounds, classify


class Status(unittest.TestCase):
    def test_exhaustive(self):
        for n,m in [(0,3),(3,0),(3,3),(2,4),(4,2)]:
            for mask in range(1 << (n*m)):
                graph = [[j for j in range(m) if mask & (1 << (m*i+j))] for i in range(n)]
                candidates = []
                for choice in itertools.product(*[[-1]+row for row in graph]):
                    used = {j for j in choice if j >= 0}
                    rows = {i for i,j in enumerate(choice) if j >= 0}
                    if len(rows) == len(used):
                        candidates.append((rows,used))
                k = max(len(rows) for rows,_ in candidates)
                maximum = [pair for pair in candidates if len(pair[0]) == k]
                for side, result in enumerate(bounds(graph,m)):
                    size = [n,m][side]
                    sets = [p[side] for p in maximum]
                    possible = set.union(*sets)
                    forced = set.intersection(*sets)
                    self.assertEqual(result, dict(always_matched=len(forced),
                        always_unmatched=size-len(possible),
                        sometimes_unmatched=len(possible-forced), unmatched_slots=size-k))

    def test_bad_matching(self):
        with self.assertRaises(ValueError):
            classify([[0],[0,1]], {0:1})

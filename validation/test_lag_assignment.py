import itertools
import random
import unittest

from lag_assignment import minimum


class AssignmentTest(unittest.TestCase):
    def test_late_competitor(self):
        self.assertEqual(minimum([[0],[0]], [0,9], [10]), {0:1})

    def test_priority(self):
        self.assertEqual(minimum([[0,1],[0]], [0,1], [0,10000]), {0:1,1:0})

    def test_exhaustive(self):
        rng = random.Random(421)
        for n, m in [(3,3),(4,2),(2,4)]:
            for mask in range(1 << (n*m)):
                graph = [[j for j in range(m) if mask & (1 << (i*m+j))] for i in range(n)]
                left = [rng.randrange(8) for _ in graph]
                right = [rng.randrange(8) for _ in range(m)]
                actual = minimum(graph, left, right)
                self.assertEqual(len(set(actual.values())), len(actual))
                self.assertTrue(all(j in graph[i] for j,i in actual.items()))

                def score(pairs):
                    return -len(pairs), sum(abs(left[i]-right[j]) for j,i in pairs)

                def brute():
                    for choice in itertools.product(*[[-1]+edges for edges in graph]):
                        pairs = [(j,i) for i,j in enumerate(choice) if j != -1]
                        if len(dict(pairs)) == len(pairs):
                            yield score(pairs)

                self.assertEqual(score(actual.items()), min(brute()))

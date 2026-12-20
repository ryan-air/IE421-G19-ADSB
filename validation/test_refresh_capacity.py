from itertools import product
import unittest
from refresh_capacity import capacity


def optimum(edges,n):
    choices = [[-1]+seq for seq in edges]
    best = (0,0)
    for solution in product(*choices):
        used = [v for v in solution if v>=0]
        if len(used)==len(set(used)):
            best = max(best,(sum(v>=0 for v in solution[:n]),sum(v>=0 for v in solution[n:])))
    return best


class Capacity(unittest.TestCase):
    def test_swap(self):
        self.assertEqual(capacity([[0,1]],[[0]]),dict(matches=1,fixed=0,flexible=1))

    def test_all_small_graphs(self):
        for mask in range(512):
            graph = [[j for j in range(3) if mask&(1<<(3*i+j))] for i in range(3)]
            for n in range(4):
                r = capacity(graph[:n],graph[n:])
                self.assertEqual((r['matches'],r['flexible']),optimum(graph,n))
                self.assertLessEqual(r['fixed'],r['flexible'])

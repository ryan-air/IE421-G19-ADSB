import unittest

from refresh_effect import compare


def run(addr, *times):
    return (addr, [(t,(42.,-88.),10) for t in times])


class Refresh(unittest.TestCase):
    def test_merges_and_new(self):
        r = compare([run(1,0,1),run(1,3,4)],[run(1,0,1,2,3,4),run(2,2)],{(1,2),(2,2)})
        self.assertEqual(r['overlap'],dict(merged=1,new=1,constant_runs=1))
        self.assertEqual(r['lost'],0)

    def test_split_and_lost(self):
        r = compare([run(1,0,1),run(2,0)],[run(1,0),run(1,1)],set())
        self.assertEqual((r['split'],r['lost']),(1,1))

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            compare([run(1,0,0)],[],set())

import unittest
import numpy as np
from path_coverage import windows, run, quantile, fit, H


def sample(i,t):
    return (f'{i:06x}',str(i),False,np.ones(7)*t,np.ones(7))


class Coverage(unittest.TestCase):
    def test_order_statistic(self):
        self.assertEqual(quantile(np.arange(19)),18)
        with self.assertRaises(ValueError):
            quantile(np.arange(18))

    def test_split(self):
        with self.assertRaises(ValueError):
            fit([sample(0,1)]*20,[sample(0,1)]*20)
        with self.assertRaises(ValueError):
            fit([sample(0,0)]*20,[sample(1,1)]*20)

    def test_joint(self):
        a = [sample(i,1) for i in range(100)]
        b = [sample(i,1) for i in range(100,200)]
        for i,r in enumerate(b):
            r[3][i%7] = 5
        c = [sample(i,2) for i in range(200,204)]
        d = run(a,b,c)
        self.assertEqual(d['all']['joint']['covered'],4)
        self.assertEqual(d['all']['raw']['covered'],0)

    def test_guard(self):
        rows = [dict(icao='ABC123',id='x',now=t,direct=None,posRate=None,
                     gaps={h:[0,0,1,1,2] for h in H}) for t in (59999,60000,61000,62000)]
        rows[2]['gaps'].pop('1')
        data,n = windows(rows,0,125000)
        self.assertEqual((len(data),n),(1,2))

    def test_small_group_fallback(self):
        scales = [sample(2,1)]*100
        cal = [sample(1,2)]*100
        self.assertEqual(fit(scales,cal)[3],{})
        cal = [sample(i*4+1,2) for i in range(100)]
        self.assertEqual(fit(scales,cal)[3],{False:2})

import unittest

from outage_radii import evaluate, radius, report, summarize


class Radii(unittest.TestCase):
    def test_rank_and_separation(self):
        cal = [('a','flight',True,[i,i,i],2,0) for i in range(19)]
        self.assertEqual(radius(cal).tolist(),[18]*3)
        with self.assertRaises(ValueError):
            radius(cal[:-1])
        for addr, name in [('a','other'), ('b','flight')]:
            with self.assertRaises(ValueError):
                list(evaluate(cal, [(addr,name,True,[1]*3,2,0)]))
        self.assertTrue(next(evaluate(cal,[('b','other',True,[1]*3,2,0)]))[1])

    def test_split_and_buffer(self):
        def row(t, key='a'):
            return dict(id=key, icao=key, now=t, direct=2, gaps={'10':[0,0,1,2,3]},
                        tangent={'10':1})
        rows = [row(i*10000) for i in range(19)]+[row(43189000),row(43190000),row(43200000,'b')]
        result = report(rows, 0)['10']
        self.assertEqual(result['calibration_pool'],19)
        self.assertEqual(result['strata']['all']['gateway_raw']['n'],1)
        self.assertEqual(summarize([(1,1),(3,2)])['coverage'],.5)

    def test_aircraft_and_blocks(self):
        from outage_radii import sensitivity
        r = sensitivity([('a',0,False,True),('a',0,False,True),('b',2,True,False)])
        self.assertEqual(r['difference']['delta'],0)
        self.assertEqual(r['blocks'][0]['conditional'],1)
        self.assertIsNone(r['blocks'][1]['raw'])
        self.assertEqual(r['blocks'][2]['conditional'],0)

    def test_cost_counts_losses_and_cubes_before_aggregation(self):
        from outage_radii import cost
        r = cost([((2,1),(2,2)), ((3,3),(3,2))])
        self.assertEqual((r['gained'],r['lost']), (1,1))
        self.assertAlmostEqual(r['volume_ratio'],16/28)
        self.assertIsNone(cost([((1,0),(1,1))])['volume_ratio'])
        with self.assertRaises(ValueError):
            cost([((1,2),(3,2))])

    def test_cluster_influence(self):
        from outage_radii import concentration
        a = [('a',(1,1)), ('a',(1,2))]
        self.assertIsNone(concentration(a)['leave_one_out'])
        r = concentration(a + [('b',(2,1))])
        self.assertEqual(r['equal_address'], .5)
        self.assertEqual(r['leave_one_out'],[0,1])

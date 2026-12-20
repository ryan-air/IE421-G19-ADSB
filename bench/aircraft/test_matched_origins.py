import unittest
from matched_origins import align, study


def row(t, address='a'):
    return dict(icao=address, now=t, group='ORD', direct=None, posRate=None, intent=False,
                turn=False, gaps={'60':[0,0,2,1]})


class Alignment(unittest.TestCase):
    def test_boundary_and_symmetry(self):
        a,b = [row(1000),row(11000)], [row(12001),row(0),row(11000,'b')]
        self.assertEqual(list(align(a,b,1000)),[(a[0],b[1])])
        self.assertEqual(list(align(b,a,1000)),[(b[1],a[0])])

    def test_ambiguity(self):
        for t in (0,2000,float('nan')):
            with self.assertRaises(ValueError):
                list(align([row(0),row(t)],[row(0)],1000))

    def test_missing_and_discordant(self):
        a,b = [[row(t) for t in range(0,30000,10000)] for _ in range(2)]
        b[0].update(turn=True,intent=True)
        del b[1]['turn']
        b[1]['gaps'] = {}
        b[2]['group'] = 'MDW'
        d = study(a,b,0)
        self.assertEqual((d['aligned'],d['same_group'],d['labeled']),(3,2,1))
        self.assertEqual(d['alert_disagreement'],[0,0,1])
        self.assertEqual(d['label_disagreement'],1)
        self.assertEqual(d['horizons']['60']['common'],1)
        self.assertEqual(d['horizons']['60']['turn_minus_gateway_m'][0]['delta'],-1)

"""Safety checks for the offline statistical study."""
import unittest
import numpy as np
from departure import crossing, plateau
from holdout import partition, fit, summarize
from intent import scores
from recurrent import forward, gradient
from research_tracks import tracks


class Experiment(unittest.TestCase):
    def test_recurrent_gradient(self):
        rng = np.random.default_rng(7)
        seq = rng.normal(size=(3,4,3))
        y = rng.normal(size=(3,3))
        w = rng.normal(size=(12,32))*.1
        v = rng.normal(size=(9,3))*.1
        for param, g in zip((w,v), gradient(seq,y,w,v)):
            direction = rng.normal(size=g.shape)
            def loss():
                residual = forward(seq,w,v)[0]-y
                return (residual**2).sum()/(2*len(y))
            step = direction*1e-6
            param += step
            hi = loss()
            param -= 2*step
            lo = loss()
            param += step
            self.assertAlmostEqual((hi-lo)/2e-6, (direction*g).sum(), places=6)

    def test_address_and_day_exclusion(self):
        x = np.random.default_rng(4).normal(size=(480,33))
        x[:,0] = np.repeat([0,1,2],160)
        x[:,2] = np.arange(480)%16
        x[:,32] = np.arange(480)%8
        a,b,c = partition(x,2)
        self.assertFalse(set(a[:,2]) & set(c[:,2]))
        self.assertFalse(set(b[:,2]) & set(c[:,2]))
        self.assertTrue(np.all(c[:,0]==2))
        errors,r,w = fit(a,b,c)
        altered = c.copy()
        altered[:,28:31] += 100
        errors2,r2,w2 = fit(a,b,altered)
        self.assertFalse(np.array_equal(errors,errors2))
        np.testing.assert_array_equal(r,r2)
        self.assertEqual(w,w2)
        altered = c.copy()
        altered[:,3:5] += 1
        np.testing.assert_array_equal(errors,fit(a,b,altered)[0])
        with self.assertRaises(ValueError):
            fit(a,b,a)

    def test_stationary_and_sparse(self):
        rows = np.zeros((2,33))
        stats = summarize(rows,np.zeros((2,7)),np.ones((2,3)))
        self.assertIsNone(stats['hybrid_gain_pct'])
        self.assertEqual(stats['coverage'],[1,1,1])
        with self.assertRaises(ValueError):
            fit(rows,rows,rows)

    def test_confidence_rejection(self):
        stats = scores(np.array([.99,.5,.01]),np.array([1,1,0]))
        self.assertEqual(stats['0.9']['accepted'],2)
        self.assertEqual(stats['0.9']['correct'],2)

    def test_departure_proxies(self):
        points = [dict(timestamp=i*5000,lat=41.99408888+i*.02,
                       lon=-87.90232777,altitude=3000) for i in range(8)]
        self.assertTrue(plateau(points))
        self.assertEqual(crossing(points,5.5),3000)
        self.assertIsNone(crossing([points[0],points[-1]],5.5))

    def test_segment_expiry(self):
        rows = [dict(icao=1,flags=0,update_mask=1,event_ts_ns=t*10**9,
                     lat_e7=419742000,lon_e7=-879073000,alt_ft=800+t*15,nac_p=10)
                for t in range(0,101,10)]
        counts = dict(candidates=0,duplicate_times=0)
        self.assertEqual(list(tracks(rows,0,counts))[0]['group'],'ORD-climb')
        self.assertFalse(list(tracks(rows[:5]+[dict(icao=1)]+rows[5:],0,counts)))

    def test_v1_to_held_out_predictions(self):
        import gzip
        import json
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        from feed import wire
        from holdout import experiment, load
        from intent import evaluate

        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with gzip.open(out/'sample.gz','wb') as sink:
                for day in range(5):
                    for i in range(50):
                        for address in range(1,13):
                            mdw = address % 3 != 0
                            row = dict.fromkeys(wire.TRACK_UPDATE_FIELDS,0)
                            row.update(msg_type=85,version=1,icao=address,callsign='TEST',
                                       event_ts_ns=(day*86400+i*10)*10**9,update_mask=1,
                                       lat_e7=417868000 if mdw else 419742000,
                                       lon_e7=(-877522000 if mdw else -879073000)+(49-i)*100000,
                                       alt_ft=6500-i*100,nac_p=9)
                            sink.write(b'H\0'+wire.encode_track_update(row))
            routes = {k:dict(ends=[],arrivals={'ENDEE.ENDEE8':[]}) for k in ('MDW','ORD')}
            (out/'geometry').write_text(json.dumps(routes))
            src = subprocess.check_output([sys.executable,root/'research_tracks.py',
                                           out/'sample.gz','0',out/'counts'])
            raw = subprocess.check_output(['node',root/'research_windows.mjs','0',
                                           out/'geometry',out/'summary'],input=src)
            (out/'windows').write_bytes(gzip.compress(raw))
            data = load(out/'windows')
            scores = experiment(data)
            self.assertEqual(scores[120]['groups']['all']['addresses'],12)
            self.assertEqual(evaluate(data,['ENDEE.ENDEE8'])['landing_MDW']['model']['n'],12)

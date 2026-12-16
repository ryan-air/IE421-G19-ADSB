import itertools
import tempfile
import unittest
from pathlib import Path

import assignment
import drift
import fields
import wire_compare


class Comparison(unittest.TestCase):
    def test_all_small_graphs(self):
        for mask in range(512):
            graph = [[j for j in range(3) if mask & (1 << (3*i+j))] for i in range(3)]
            best = max(sum(j in graph[i] for i,j in enumerate(p))
                       for p in itertools.permutations(range(3)))
            self.assertEqual(len(assignment.assign(graph,True)),best)
        self.assertEqual(len(assignment.assign([[0,1],[0]],False)),1)

    def test_crc(self):
        raw = bytes.fromhex('8D40621D58C382D690C8AC2863A7')
        me = fields.validate(raw)
        for i in range(107):
            bad = (int.from_bytes(raw,'big') ^ (1<<i)).to_bytes(14,'big')
            with self.assertRaises(ValueError):
                fields.validate(bad)
            self.assertEqual(fields.validate(bad,True),me)
        for n in range(14):
            with self.assertRaises(ValueError):
                fields.validate(raw[:n])
        self.assertIsNone(fields.validate(bytes([19<<3])+bytes(13)))

    def test_fields(self):
        for code in range(4096):
            me = (21<<51) | (code<<36)
            self.assertEqual(fields.baseline(me),fields.packed(me))
        self.assertEqual(fields.packed((29<<51)|(9<<13))['nacp'],9)
        with self.assertRaises(ValueError):
            fields.packed((29<<51)|(1<<45))
        with self.assertRaises(ValueError):
            fields.packed(1<<22,'5,0')

    def test_feed(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'feed'
            raw = bytearray(72)
            raw[:3] = b'U\x01\x01'
            raw[68] = 15
            raw[71] = 1
            path.write_bytes(b'H\0'+raw)
            for mode in (False,True):
                self.assertEqual(wire_compare.inspect(path,mode)[0],
                                 dict(records=1,integrity=1,reserved=1))
            path.write_bytes(b'H\0'+raw[:-1])
            for mode in (False,True):
                with self.assertRaises(ValueError):
                    wire_compare.inspect(path,mode)

    def test_tail_retention(self):
        run = [(i,(41,-87),10) for i in range(19)] + [(19,(42,-87),10)]
        [(q,mid,p95,change,flagged,n)] = drift.measure(run)
        self.assertEqual((q,mid,p95,change,n),(10,0,0,0,20))
        self.assertIsNone(flagged)

    def test_fault_injection(self):
        from repair_compare import EXAMPLE, flip, trial, lookup
        for fn in (trial,lookup):
            self.assertEqual(fn(EXAMPLE),EXAMPLE[4:11])
            self.assertIsNone(fn(EXAMPLE[:-1]))
            self.assertIsNone(fn(flip(5,17)))
            self.assertEqual(fn(flip(105)),EXAMPLE[4:11])

    def test_expiry_breaks_time_comparison(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'feed'
            def record(kind,t):
                size = 72 if kind==85 else 16
                return bytes([size,0,kind,1])+bytes(6)+t.to_bytes(8,'little')+bytes(size-16)
            path.write_bytes(record(85,100)+record(85,99)+record(68,101)+record(85,80))
            for direct in (True,False):
                self.assertEqual(wire_compare.inspect(path,direct)[0],dict(records=4,backward=1))

    def test_spatial_boundaries(self):
        step = assignment.MATCH_DEG
        rows = [(0,0,0,2),(1,-step,0,2),(2,step,0,2)]
        points = [(0,0,0),(1,-step/2,0),(2,step/2,0)]
        self.assertEqual(list(assignment.spatial(points,rows)),[[0],[0,1],[0,2]])

    def test_selected_state(self):
        me = (29<<51)|(1<<49)
        invalid = fields.packed(me)
        for key in ('alt','baro','hdg','fms','ap'):
            self.assertNotIn(key,invalid)
        populated = fields.packed(me|(2<<36)|(1<<27)|(1<<26)|(256<<17)|(1<<9)|(1<<8))
        self.assertEqual((populated['alt'],populated['baro'],populated['hdg'],populated['ap']),
                         (32,800,180,1))

    def test_semantic_gzip(self):
        import gzip
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'feed.gz'
            frame = bytearray(72)
            frame[:2] = b'U\x01'
            frame[55] = 12
            frame[64:66] = (36000).to_bytes(2,'little')
            path.write_bytes(gzip.compress(b'H\0'+frame))
            for direct in (False, True):
                self.assertEqual(wire_compare.inspect(path,direct)[0],
                                 dict(records=1,integrity=1,air_data=1))

    def test_gnss_provenance(self):
        from gnss import audit
        import json
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            row = dict(st='ok',df=17,tc=21,hex='8D40621D58C382D690C8AC2863A7',
                       icao='40621D',t=1)
            (path/'frames.jsonl').write_text(json.dumps(row)+'\n')
            with self.assertRaisesRegex(ValueError,'provenance'):
                audit(path)

    def test_reference_only_target(self):
        import json
        from repair_compare import EXAMPLE
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'frames'
            body = (int.from_bytes(EXAMPLE[:4],'big')<<80) | ((29<<51|1<<49)<<24)
            frame = body | fields.remainder(body)
            row = dict(st='ok',df=17,tc=29,hex=f'{frame:028x}',
                       tgt=dict(tcas=0,nacp=0,nicbaro=0,sil=0,alt=32000))
            path.write_text(json.dumps(row)+'\n')
            self.assertEqual(fields.compare(path)['packed']['reference_only_alt'],1)

    def test_sil_supplement(self):
        # Feed v1 section 5 packs the per-sample indicator in bit 2.
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'sil'
            data = bytearray()
            for value in range(9):
                raw = bytearray(72)
                raw[:2] = b'U\x01'
                raw[69] = value
                data.extend(b'H\0'+raw)
            path.write_bytes(data)
            for direct in (False,True):
                self.assertEqual(wire_compare.inspect(path,direct)[0],
                                 dict(records=9,per_sample_sil=4,integrity=1))

    def test_change_only_diagnostics(self):
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'validation'))
        from position_audit import reconcile
        row = dict(update_mask=1,icao=1,event_ts_ns=0,lat_e7=0,lon_e7=0)
        fix = dict(icao='000001',pos=[0,0,'local'],tc=7,t=0)
        reports = {'000001':[(0,0,0,'2'),(10**9,0,0,'2')]}
        result = reconcile([fix,dict(fix,t=1)],[row],reports)
        self.assertEqual(result['primary_matches'],1)
        self.assertEqual(result['timed_all_fixes_matched'],2)
        self.assertEqual(result['nearby_sbs_only_msg2'],1)

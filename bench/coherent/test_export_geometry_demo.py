"""Check the public geometry export and replay its position reports."""
import hashlib
import json
import os
from pathlib import Path
import unittest

from export_geometry_demo import CLOCK, EXPECTED, OUTPUT, add_positions, export, group_candidates


class GeometryExportTest(unittest.TestCase):
    def setUp(self):
        skipped = dict(start=24, end=30, status="insufficient phase calibration")
        tracks = {k: dict(trials=[skipped]) for k in EXPECTED}
        capture = dict(inputs=["a", "b"], decoderSha256="decoder")
        self.ref = json.dumps(dict(**capture, tracks=tracks)).encode()
        rows = [dict(tick=24*CLOCK + i*10000, payload="8D"+key+"0"*20, lane="1:1",
                     matlab=dict(beam=True, rx1=False, rx2=False), windowedSingle=False,
                     rtl=False, alsoMagnitude=False, private="omit")
                for key, count in EXPECTED.items() for i in reversed(range(count))]
        self.report = dict(**capture, referenceSha256=hashlib.sha256(self.ref).hexdigest(),
                           candidates=rows, groups=group_candidates(rows))

    def test_whitelist_and_retimed_candidates(self):
        rows = self.report["candidates"]
        last = rows[-1]
        rows.extend([dict(last, tick=last["tick"]+1, lane="4:1", rtl=True),
                     dict(last, lane="flip1:1"), dict(last, tick=25*CLOCK, lane="flip4:1"),
                     dict(last, lane="16:1", matlab=dict(last["matlab"], beam=False))])
        self.report["groups"] = group_candidates(rows)
        result = export(self.report, self.ref)
        self.assertEqual(set(result), {"inputs", "tracks"})
        self.assertEqual(result["tracks"]["A0B659"][0], dict(
            tick=24*CLOCK, payload=last["payload"], weights=["1:1", "4:1"],
            rtl=True, alsoMagnitude=False))
        for key, n in EXPECTED.items():
            ticks = [e["tick"] for e in result["tracks"][key]]
            self.assertEqual(ticks, sorted(set(ticks)))
            self.assertEqual(len(ticks), n)

    def test_single_on_another_lane_vetoes_whole_group(self):
        rows = self.report["candidates"]
        rows.append(dict(rows[0], lane="flip1:1", windowedSingle=True))
        with self.assertRaisesRegex(ValueError, "groups disagree"):
            export(self.report, self.ref)
        self.report["groups"] = group_candidates(rows)
        with self.assertRaisesRegex(ValueError, "number"):
            export(self.report, self.ref)

    def test_binding_and_window_end(self):
        with self.assertRaisesRegex(ValueError, "original"):
            export(dict(self.report, inputs=["b", "a"]), self.ref)
        with self.assertRaisesRegex(ValueError, "original"):
            export(self.report, self.ref + b" ")
        rows = self.report["candidates"]
        rows[0]["tick"] = 30*CLOCK
        self.report["groups"] = group_candidates(rows)
        with self.assertRaisesRegex(ValueError, "skipped"):
            export(self.report, self.ref)

    def test_same_tick_cannot_carry_two_payloads(self):
        rows = self.report["candidates"]
        rows.append(dict(rows[0], payload=rows[0]["payload"][:-1]+"1"))
        self.report["groups"] = group_candidates(rows)
        with self.assertRaisesRegex(ValueError, "distinct"):
            export(self.report, self.ref)

    @unittest.skipUnless(os.environ.get("ADSB_BUILD"), "requires the offline C++ tools")
    def test_reproduce_public_positions(self):
        data = json.loads(OUTPUT.read_text())
        for replies in data["tracks"].values():
            for reply in replies:
                reply.pop("position", None)
        add_positions(data, Path(os.environ["ADSB_BUILD"]).resolve() / "tools")
        self.assertEqual(data, json.loads(OUTPUT.read_text()))
        self.assertEqual(sum("position" in r for rows in data["tracks"].values() for r in rows), 16)

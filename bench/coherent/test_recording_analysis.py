import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np

from analyze_recording import Channel, alignment, observe
from fit_recording import compare, pilots
from fit_pass_array import study


class RecordingAnalysisTest(unittest.TestCase):
    def test_formats_and_sigmf_use_declared_units(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input"
            for fmt, dtype, raw, expected in [
                    ("cu8", "u1", [0,255], -1+1j), ("cs8", "i1", [-64,64], -.5+.5j),
                    ("cs16", "<i2", [-16384,16384], -.5+.5j),
                    ("sc16q11", "<i2", [-1024,1024], -.5+.5j), ("cf32", "<f4", [-.5,.5], -.5+.5j)]:
                np.array(raw,dtype=dtype).tofile(path)
                self.assertAlmostEqual(Channel(path,fmt,4e6).samples(0,1)[0], expected)
            path.rename(path.with_suffix(".sigmf-data"))
            meta = path.with_suffix(".sigmf-meta")
            obj = {"global":{"core:datatype":"cf32_le","core:sample_rate":4e6}}
            meta.write_text(json.dumps(obj))
            self.assertEqual(Channel(meta).rate, 4e6)
            obj["captures"] = [{"core:sample_start":100}]
            meta.write_text(json.dumps(obj))
            with self.assertRaises(ValueError):
                Channel(meta)

    def test_offset_sign_and_drift_rejection(self):
        a = [(i*100, str(i), 0) for i in range(20)]
        for samples in [-7, 9]:
            b = [(t+samples*3, p, s) for t,p,s in a]
            self.assertEqual(alignment([a,b],4e6,None)[:2], (samples,20))
            with self.assertRaisesRegex(ValueError,"inconsistent"):
                alignment([a[:2],b[:2]],4e6,samples+5)
        with self.assertRaisesRegex(ValueError,"inconsistent"):
            alignment([a,[(t+i*3,p,s) for i,(t,p,s) in enumerate(a)]],4e6,None)

    def test_prior_phase_and_beam_snr_at_four_megasamples(self):
        rng = np.random.default_rng(73)
        rate, n = 4_000_000, 400_000
        pair = [(rng.normal(size=n)+1j*rng.normal(size=n)).astype("<c8") for _ in range(2)]
        events = []
        for i,start in enumerate(range(80000,n-480,40000)):
            events.append((3*start,"8DAABCDE"+f"{i:020X}",0))
            pair[0][start:start+480] += 15
            pair[1][start:start+480] += 15j
        with tempfile.TemporaryDirectory() as directory:
            channels = []
            for i,x in enumerate(pair):
                path = Path(directory)/str(i)
                x.tofile(path)
                channels.append(Channel(path,"cf32",rate))
            rows = observe(channels,[events,events],0,{}, {})["AABCDE"]["events"]
            self.assertTrue(all(e["beamSnrDb"] is None for e in rows[:3]))
            self.assertAlmostEqual(rows[-1]["rx2AppliedDeg"], -90, delta=2)
            self.assertGreater(rows[-1]["beamSnrDb"], max(rows[-1]["channelSnrDb"]))

    def test_reused_channels_and_empty_aircraft_holdout(self):
        base = dict(schema="adsb-recording-rf-v1",clockHz=12e6,inputs=["a","b"],tracks={})
        site = dict(rx1=[0,0,0],baroToEllipsoidOffsetM=0)
        with self.assertRaisesRegex(ValueError,"reuses"):
            compare(base,dict(base,inputs=["b","c"]),site,3,None)
        with self.assertRaisesRegex(ValueError,"held-out aircraft"):
            compare(base,None,site,3,None)
        self.assertEqual(pilots(base), [])

    def test_validation_excludes_its_aircraft_from_every_training_fit(self):
        pos = [0.02, 0.01, 2000]
        train = [(key, pos, 20.) for key in ("000001","000002","000003") for _ in range(8)]
        held = [("000003", pos, 20.)] * 8
        site = dict(rx1=[0,0,0],baroToEllipsoidOffsetM=0)
        with patch("fit_pass_array.fit", return_value=({"offsetDeg":0,"enuM":[1,0,0]},None,0)) as fit:
            r = study(train, {}, site, None, 1., held)
        for call in fit.call_args_list:
            self.assertEqual(set(call.args[2]), {"000001","000002"})
        self.assertEqual(r["testAircraft"], 1)
        self.assertEqual(r["trainBursts"], 16)

    @unittest.skipUnless(os.environ.get("ADSB_BUILD"), "requires the offline C++ tools")
    def test_sigmf_cli_against_four_megasample_truth(self):
        tools = Path(os.environ["ADSB_BUILD"]).resolve() / "tools"
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "synth"
            subprocess.run([tools / "adsb-iqsynth", "-o", prefix, "--rate", "4000000",
                            "--format", "cu8", "--aircraft", "20", "--duration", "0.5",
                            "--max-range", "20", "--ground", "0", "--seed", "19"],
                           check=True, capture_output=True)
            meta = prefix.with_suffix(".sigmf-meta")
            output = Path(tmp) / "report.json"
            subprocess.run([sys.executable, Path(__file__).with_name("analyze_recording.py"),
                            meta, "--tools", tools, "--carrier", "--output", output], check=True)
            r = json.loads(output.read_text())
            truth = {row["adsb:hex"] for row in json.loads(meta.read_text())["annotations"]}
            events = [e for track in r["tracks"].values() for e in track["events"]]
            self.assertTrue(events)
            self.assertTrue(any(e["carriers"][0] is not None for e in events))
            self.assertTrue(any(e["channelSnrDb"][0] is not None for e in events))
            self.assertTrue(all(e["payload"] in truth and e["decodedChannels"] == [1] and
                                e["beamSnrDb"] is None for e in events))

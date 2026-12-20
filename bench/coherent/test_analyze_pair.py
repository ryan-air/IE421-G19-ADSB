"""Check full-window report compatibility, receiver order and safe publication."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import analyze_pair
from summarize_batch import summarize
from track_pass import RATE, sha


class PairTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "analysis"
        self.stamp = "20261209T083752.497288543"
        stem = f"20261209T082030_{self.stamp}_20261209T083936"
        self.paths = [self.root / f"{stem}_rx{i}.dat" for i in (1, 2)]
        for i, path in enumerate(self.paths):
            path.write_bytes(bytes([i]) * 400)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        for path in (self.root / "adsb-demod", self.tools / "adsb-demod", self.tools / "adsb-sic"):
            path.write_text(str(path))
        self.reference, self.site = self.root / "reference.json", self.root / "site.json"
        self.beam = dict(schema="adsb-recording-rf-v1", samples=[100, 100], rate=RATE, clockHz=12_000_000,
                         formats=["sc16q11"] * 2, decoderSha256=sha(self.root / "adsb-demod"),
                         inputs=[sha(p) for p in self.paths], tracks={})
        inputs = ["a" * 64, "b" * 64]
        self.reference.write_text(json.dumps(dict(self.beam, inputs=inputs)))
        self.site.write_text(json.dumps(dict(inputs=inputs, rx1=[0, 0, 0], baroToEllipsoidOffsetM=0,
                                             spacingM=3.048)))

    def run_pair(self):
        analyze_pair.run(*self.paths, self.root, self.reference, self.site, self.output, self.tools)

    def test_complete_clip_and_separate_decoder_builds(self):
        clean = [(i * 100, f"8D00000{i}") for i in range(1, 4)]
        extra = [(500, "8D123456")]
        first = dict(clean=clean, ordinary=clean, legacy=clean, fallback=clean, sic=clean + extra)
        second = dict.fromkeys(first, clean + extra)
        with patch("analyze_pair.analyze", return_value=self.beam), \
                patch.object(analyze_pair.recovery, "decode", side_effect=[first, second]) as decoder:
            self.run_pair()
        for call, path in zip(decoder.call_args_list, self.paths):
            self.assertEqual(call.args[0], self.tools)
            self.assertEqual(call.args[2], [path, "--format", "sc16q11", "--rate", str(RATE)])
        summary, [row] = summarize(self.output, expected=1)
        self.assertEqual(row["timestamp"], self.stamp)
        self.assertEqual(row["rx1_sic_companion"], 1)
        self.assertEqual(row["rx2_sic_companion"], 0)
        self.assertEqual(summary["seconds"], 100 / RATE)
        self.assertEqual(summary["phase"]["unscored_windows"], 1)
        provenance = summary["provenance"]
        self.assertEqual(provenance["beam_decoder"], self.beam["decoderSha256"])
        self.assertEqual(provenance["recovery_tools"]["adsb-demod"], sha(self.tools / "adsb-demod"))
        self.assertEqual(provenance["site"], sha(self.site))
        with self.assertRaises(FileExistsError):
            self.run_pair()

    def test_wrong_order_or_site_fails_before_decoding(self):
        with self.assertRaisesRegex(ValueError, "matching"):
            analyze_pair.window_stamp(*reversed(self.paths))
        self.site.write_text('{"inputs":[]}')
        with self.assertRaisesRegex(ValueError, "site"):
            self.run_pair()
        self.assertFalse(self.output.exists())

    def test_competing_writer_keeps_its_results(self):
        existing = self.root / "winner"
        existing.write_text("already published")
        targets = dict(beam=self.root / "first", phase=existing)
        with self.assertRaises(FileExistsError):
            analyze_pair.publish(self.tools, dict(beam={}, phase={}), targets)
        self.assertEqual(existing.read_text(), "already published")
        self.assertFalse(targets["beam"].exists())

"""Check that workbench configuration and recording validation are backend-neutral."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from generators import cpp_args, read_recording
from server import FIELDS, PRESETS, configure, export_replay, fixture


class GeneratorTest(unittest.TestCase):
    def test_default_keeps_legacy_cpp_commands(self):
        settings = configure({"aircraft": 12, "duration": 2})
        self.assertEqual(settings["generator"], "cpp")
        fields = [key for group in FIELDS.values() for key in group]
        args = cpp_args(settings, fields)
        self.assertEqual(args[args.index("--aircraft")+1], "12")
        self.assertNotIn("--scenario", args)

    def test_scheduled_payloads_share_validation(self):
        raw = PRESETS["Scheduled collisions"] | {"schedule": fixture()}
        cpp = configure(raw)
        matlab = configure(raw | {"generator": "matlab"})
        self.assertEqual(cpp["schedule"], matlab["schedule"])
        bad = fixture()
        bad[0]["hex"] = bad[0]["hex"][:-1] + ("1" if bad[0]["hex"][-1] == "0" else "0")
        for backend in ("cpp","matlab"):
            with self.subTest(backend=backend), self.assertRaisesRegex(ValueError,"CRC"):
                configure(raw | {"generator": backend,"schedule": bad})

    def test_matlab_requires_supported_options(self):
        settings = configure({"generator": "matlab","format": "cf32","aircraft": 12})
        self.assertEqual(settings["aircraft"],12)
        with self.assertRaisesRegex(ValueError,"Effective Earth"):
            configure({"generator": "matlab","k_factor": 3})
        with self.assertRaisesRegex(ValueError,"MATLAB seeds"):
            configure({"generator": "matlab","seed": 2**32})

    @patch("server.run_tool")
    def test_replay_uses_decoded_frames_and_receiver_coordinates(self, run_tool):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            coords = [41.88, -87.63]
            self.assertIsNone(export_replay(path, path, coords))
            importer = path / "adsb-beast-import"
            importer.touch()
            frames = path / "cpp.beast"
            frames.touch()
            self.assertIsNone(export_replay(path, path, coords))
            run_tool.assert_not_called()
            frames.write_bytes(b"decoded")
            self.assertEqual(export_replay(path, path, coords), "scenario.adsbrec")
            run_tool.assert_called_once_with(
                [str(importer), "cpp.beast", "-o", "scenario.adsbrec", "--source",
                 "synthetic-iq", "--receiver", "41.88,-87.63"], path, "replay.log")

    def test_same_recording_contract_for_both_producers(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path/"scenario.sigmf-data").write_bytes(bytes(16))
            settings = configure({"format": "cf32"})
            for receiver in ({"lat": 41, "lon": -87},{"origin_lla": [41,-87,180]}):
                metadata = {"global": {"core:datatype":"cf32_le","core:sample_rate":2400000,
                    "adsb:receiver":receiver, "adsb:stats":{"samples":2}},
                    "annotations":[{"core:sample_start":0,"core:sample_count":2}]}
                target = path/"scenario.sigmf-meta"
                target.write_text(json.dumps(metadata))
                actual, coordinates, size = read_recording(path,settings,16)
                self.assertEqual(actual,metadata)
                self.assertEqual((coordinates,size),([41,-87],16))
                with self.assertRaisesRegex(ValueError,"size limit"):
                    read_recording(path,settings,8)


if __name__ == "__main__":
    unittest.main()

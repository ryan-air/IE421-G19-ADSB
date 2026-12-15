"""Check that workbench configuration and recording validation are backend-neutral."""

import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from generators import cpp_args, read_recording
from server import App, FIELDS, Handler, PRESETS, configure, dashboard_origin, export_replay, fixture, score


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
        with self.assertRaisesRegex(ValueError,"Mode A/C"):
            configure({"generator": "matlab","modeac_rate": 3})
        with self.assertRaisesRegex(ValueError,"MATLAB seeds"):
            configure({"generator": "matlab","seed": 2**32})

    def test_terrain_and_earth_controls(self):
        for generator in ("matlab", "cpp"):
            options = configure(PRESETS["Radio horizon"] | {
                "generator": generator, "schedule": fixture(), "terrain": True,
                "antenna": "top", "ppm": 12, "tx_shadow": 10})
            self.assertEqual(options["generator"], generator)
            self.assertEqual(options["k_factor"], 3)
            with self.assertRaisesRegex(ValueError,"terrain"):
                App(Path("."), Path("."), None, Path("matlab")).start(options)
            with self.assertRaises(ValueError):
                configure(options | {"terrain": "/tmp/not-allowed.asc"})
        args = cpp_args(options, [], Path("/grid.asc"))
        self.assertEqual(args[args.index("--terrain")+1], "/grid.asc")

    @patch("server.run_tool", side_effect=ValueError("stop before rendering"))
    def test_matlab_workbench_sends_versioned_request_and_local_grid(self, run_tool):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            grid = path / "elevation.asc"
            app = App(path, path, None, Path("matlab"), terrain=grid)
            app.runs["test"] = {}
            options = configure({"generator": "matlab", "terrain": True, "antenna": "bottom", "ppm": 12})
            app.execute("test", path, options)
            request = json.loads((path / "matlab-scenario.json").read_text())
            self.assertEqual(request, {"version": 2, **options})
            self.assertNotIn(str(grid), json.dumps(request))
            self.assertEqual(run_tool.call_args.kwargs["env"]["ADSB_WORKBENCH_TERRAIN"], str(grid))
            self.assertIn("getenv('ADSB_WORKBENCH_TERRAIN')", run_tool.call_args.args[0][-1])

    def test_dashboard_origin_is_opt_in_and_local(self):
        self.assertIsNone(App(Path("."), Path("."), None).dashboard_origin)
        self.assertEqual(dashboard_origin("http://127.0.0.1:8001"), "http://127.0.0.1:8001")
        for value in ("*", "http://localhost:8001/", "http://127.0.0.1:8001.evil", "http://localhost:65536"):
            with self.assertRaises(argparse.ArgumentTypeError):
                dashboard_origin(value)

    def test_dashboard_framing_keeps_api_same_origin(self):
        handler = object.__new__(Handler)
        handler.server = argparse.Namespace(server_port=8765)
        handler.send_response = lambda status: None
        origin = "http://127.0.0.1:8001"
        for parent in (None, origin):
            handler.app = App(Path("."), Path("."), None, dashboard_origin=parent)
            headers = {}
            handler.send_header = headers.__setitem__
            handler.headers_for(200, "text/html", 100)
            self.assertIn("frame-ancestors " + (parent or "'none'") + ";", headers["Content-Security-Policy"])
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            handler.headers = {"Host": "127.0.0.1:8765", "Origin": origin}
            self.assertFalse(handler.local())
            handler.headers["Origin"] = "http://127.0.0.1:8765"
            self.assertTrue(handler.local())

    def test_known_decoder_origin_with_repeated_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            payload = fixture()[0]["hex"]
            annotations = [{"core:label": "DF17", "adsb:sample_pos": pos, "adsb:hex": payload,
                            "adsb:snr_db": 20, "adsb:collided": False} for pos in (1000, 2000)]
            metadata = {"global": {"core:sample_rate": 2400000, "adsb:stats": {"samples": 3000}},
                        "annotations": annotations}
            (path/"scenario.sigmf-meta").write_text(json.dumps(metadata))
            frame = (5000).to_bytes(6,"big") + bytes([100]) + bytes.fromhex(payload)
            (path/"cpp.beast").write_bytes(b"\x1a3" + frame.replace(b"\x1a",b"\x1a\x1a"))
            result = score(path,"cpp","cpp.beast")
            self.assertEqual((result["matched"],result["truth"],result["unmatched"]), (1,2,0))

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

"""Local SigMF imports use the submitted samples and never need a generator."""

import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from threading import Event, Thread
from unittest.mock import patch

from recordings import receiver_position, validate_pair
from server import App, Handler, MAX_IQ_BYTES

INFO = {"core:datatype": "ci16_le", "core:sample_rate": 2400000}
FRAME = {"core:sample_start": 0, "core:sample_count": 288, "core:label": "DF17",
         "adsb:sample_pos": 0, "adsb:hex": "8D40621D58C382D690C8AC2863A7",
         "adsb:snr_db": 25, "adsb:collided": False}


def metadata(info=None, **fields):
    return json.dumps({"global": INFO | (info or {}), **fields}).encode()


class RecordingTest(unittest.TestCase):
    def test_prepared_pair_is_visible_only_with_both_replays_and_rf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = App(root, root, readsb=None)
            run_id = "0123456789abcdef"
            run = root / run_id
            run.mkdir()
            (run / "prepared.json").write_text(json.dumps(dict(label="Pair", channels=["A", "B"])))
            for name in ("scenario.adsbrec", "beam.json"):
                (run / name).touch()
            self.assertIsNone(app.prepared_run(run_id))
            (run / "rx2.adsbrec").touch()
            self.assertEqual(app.prepared_run(run_id)["channels"], ["A", "B"])
            self.assertIsNone(app.prepared_run("../" + run_id))

    def test_prepared_list_is_empty_before_the_output_directory_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            handler = object.__new__(Handler)
            handler.app = App(root, root / "runs", readsb=None)
            handler.path = "/api/prepared-recordings"
            handler.local = lambda: True
            answers = []
            handler.respond = lambda value, status=200: answers.append((value, status))
            handler.do_GET()
            self.assertEqual(answers, [([], 200)])
            run = root / "runs" / "0123456789abcdef"
            run.mkdir(parents=True)
            (run / "prepared.json").write_text(json.dumps(dict(label="One", channels=["A"])))
            for name in ("scenario.adsbrec", "beam.json"):
                (run / name).touch()
            handler.do_GET()
            self.assertEqual([run["id"] for run in answers[-1][0]], ["0123456789abcdef"])

    def test_packet_and_fleet(self):
        for datatype, width in (("cu8", 2), ("ci8", 2), ("ci16_le", 4), ("cf32_le", 8)):
            raw = metadata({"core:datatype": datatype, "adsb:stats": {"samples": 300}}, annotations=[FRAME])
            meta, truth = validate_pair(raw, 300 * width, MAX_IQ_BYTES)
            self.assertTrue(truth)
            self.assertIsNone(receiver_position(meta["global"]))
        for receiver in ({"origin_lla": [41, -88, 300]}, {"lat": 41, "lon": -88}):
            self.assertEqual(receiver_position({"adsb:receiver": receiver}), [41, -88])

    def test_generic_annotations_are_not_transmission_truth(self):
        raw = metadata(annotations=[{"core:sample_start": 2, "core:label": "unknown signal"}])
        self.assertFalse(validate_pair(raw, 1200, MAX_IQ_BYTES)[1])

    def test_invalid_metadata(self):
        for raw in (
            b"{", b"[]", metadata({"core:sample_rate": float("nan")}),
            metadata({"core:sample_rate": 1e6}), metadata({"core:num_channels": 2}),
            metadata({"core:datatype": "ci16_be"}), metadata({"adsb:stats": {"samples": 301}}),
            metadata({"adsb:receiver": {"origin_lla": [91, -88, 300]}}),
            metadata(captures=[{}, {}]), metadata(captures=[{"core:sample_start": 5}]),
            metadata(annotations=[FRAME, {"core:sample_start": 290}]),
            metadata(annotations=[FRAME | {"adsb:sample_pos": 300}]),
            metadata(annotations=[FRAME | {"core:sample_count": 301}]),
            metadata(annotations=[FRAME | {"adsb:hex": "ABCD"}]),
            metadata(annotations=[FRAME | {"core:label": "DF11"}]),
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                validate_pair(raw, 1200, MAX_IQ_BYTES)
        for size in (0, 1201, MAX_IQ_BYTES + 4):
            with self.assertRaises(ValueError):
                validate_pair(metadata(), size, MAX_IQ_BYTES)

    def test_failed_import_releases_run_and_discards_partial_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "tools").mkdir()
            (path / "tools/adsb-demod").touch()
            output = path / "runs"
            output.mkdir()
            app = App(path, output, readsb=None)
            raw = metadata({"core:sha512": hashlib.sha512(bytes(8)).hexdigest()})
            for data, error in ((bytes(4), "ended early"), (b"bad data", "checksum mismatch")):
                with self.assertRaisesRegex(ValueError, error):
                    app.import_recording(raw, BytesIO(data), 8, {})
                self.assertFalse(app.active)
                self.assertEqual(app.runs, {})
                self.assertEqual(list(output.iterdir()), [])
            for options in ({"generator": "matlab"}, {"retry": "yes"}, {"readsb": True}):
                with self.assertRaises(ValueError):
                    app.import_recording(raw, BytesIO(bytes(8)), 8, options)
            app.active = True
            with self.assertRaisesRegex(ValueError, "in progress"):
                app.import_recording(raw, BytesIO(bytes(8)), 8, {})

    def test_beam_import_discards_both_channels_on_truncated_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            for name in ("adsb-demod", "adsb-beast-import", "adsb-decode", "adsb-carrier"):
                (root / "tools" / name).touch()
            output = root / "runs"
            output.mkdir()
            app = App(root, output, readsb=None)
            spec = {"channels": [{"meta": 0, "data": 16, "name": "file.dat"}] * 2,
                    "format": "sc16q11", "rate": 2400000}
            with self.assertRaisesRegex(ValueError, "ended early"):
                app.import_beam(spec, BytesIO(bytes(24)), 32)
            self.assertFalse(app.active)
            self.assertEqual(app.runs, {})
            self.assertEqual(list(output.iterdir()), [])

    def test_replay_is_ready_while_rf_is_running_and_survives_rf_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = App(root, root, readsb=None)
            run, directory = app.reserve_run()
            app.runs[run] = dict(status="running", mapStatus="running", beamStatus="running", files=[])
            allow_failure, map_ready = Event(), Event()

            def measure(*args):
                allow_failure.wait(3)
                app.update(run, beamStatus="error", beamError="Unstable RX2 clock")

            update = app.update
            def observe(run_id, **changes):
                update(run_id, **changes)
                if changes.get("mapStatus") == "ready":
                    map_ready.set()

            with patch.object(app, "measure_beam", side_effect=measure), patch.object(app, "update", side_effect=observe), \
                    patch("server.run_tool"), patch("server.export_replay", return_value="scenario.adsbrec"):
                worker = Thread(target=app.execute_import, args=(run, directory, directory / "iq", [], [], None))
                worker.start()
                try:
                    self.assertTrue(map_ready.wait(2))
                    self.assertEqual(app.runs[run]["files"], ["scenario.adsbrec"])
                    self.assertEqual(app.runs[run]["beamStatus"], "running")
                    self.assertTrue(app.active)
                finally:
                    allow_failure.set()
                    worker.join()
            self.assertEqual(app.runs[run]["mapStatus"], "ready")
            self.assertEqual(app.runs[run]["beamStatus"], "error")
            self.assertFalse(app.active)

"""Local SigMF imports use the submitted samples and never need a generator."""

import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest

from recordings import receiver_position, validate_pair
from server import App, MAX_IQ_BYTES

INFO = {"core:datatype": "ci16_le", "core:sample_rate": 2400000}
FRAME = {"core:sample_start": 0, "core:sample_count": 288, "core:label": "DF17",
         "adsb:sample_pos": 0, "adsb:hex": "8D40621D58C382D690C8AC2863A7",
         "adsb:snr_db": 25, "adsb:collided": False}


def metadata(info=None, **fields):
    return json.dumps({"global": INFO | (info or {}), **fields}).encode()


class RecordingTest(unittest.TestCase):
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

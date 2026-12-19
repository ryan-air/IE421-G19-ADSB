import io
from pathlib import Path
import tarfile
import tempfile
import unittest
import zipfile

from map_capture import classify, convert, inspect, named_capture_day


class MapCaptureTest(unittest.TestCase):
    def test_named_capture_day(self):
        self.assertEqual(str(named_capture_day("20261208_rx1-clean.beast")), "2026-12-08")
        self.assertEqual(str(named_capture_day("day/20261119093600_beast_binary.dat")), "2026-11-19")
        self.assertIsNone(named_capture_day("20261208T235959.1_20261209T000100.1_rx1.dat"))
        self.assertIsNone(named_capture_day("20261939_rx2-clean.beast"))
        self.assertIsNone(named_capture_day("flight.beast"))

    def test_frame_boundaries_and_box_names(self):
        frame = b"\x1a3" + (b"\x1a\x1a" + bytes(20))
        self.assertEqual(classify("unknown.bin", frame * 2)["kind"], "beast")
        self.assertEqual(classify("unknown.dat", frame + b"padding")["kind"], "iq")
        self.assertEqual(classify("20261208T211731.461248969_rx2.dat", b"")["rate"], 2400000)
        rtl = "20261214T192114.916818175_RX_RTLSDR1.dat"
        self.assertEqual(classify(rtl, b""), {"kind": "iq", "format": "cu8", "rate": 2400000})
        self.assertEqual(str(named_capture_day(rtl)), "2026-12-14")
        self.assertNotIn("rate", classify("other_rx2.dat", b""))

    def test_mislabeled_tar_and_regular_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "test.tar.bz2")
            with tarfile.open(path, "w:gz") as tar:
                alias = tarfile.TarInfo("link.dat")
                alias.type = tarfile.SYMTYPE
                alias.linkname = "/tmp/elsewhere"
                tar.addfile(alias)
                recording = b"ADSBREC1fixture"
                item = tarfile.TarInfo("../example")
                item.size = len(recording)
                tar.addfile(item, io.BytesIO(recording))
            choices = inspect(path, path.name, 0)
            self.assertEqual([c["kind"] for c in choices], ["recording"])
            dest = Path(tmp, "result")
            convert(path, choices[0], {}, None, dest)
            self.assertEqual(dest.read_bytes(), recording)

    def test_archive_selection_and_metadata_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "clips.zip")
            with zipfile.ZipFile(path, "w") as archive:
                for name in ["a.sigmf-data", "a.sigmf-meta", "b.sigmf-data", "clip.sc16q11", "video.mp4"]:
                    archive.writestr(name, bytes(128))
            choices = inspect(path, path.name, 0)
            self.assertEqual([c["name"] for c in choices], ["a.sigmf-data", "clip.sc16q11"])
            self.assertEqual(choices[0]["meta"], "a.sigmf-meta")
            with self.assertRaisesRegex(ValueError, "sample rate"):
                convert(path, choices[1], {}, None, Path(tmp, "output"))
            path.write_bytes(bytes(256))
            with self.assertRaisesRegex(ValueError, "matching"):
                inspect(path, "a.sigmf-data", 0)


if __name__ == "__main__":
    unittest.main()

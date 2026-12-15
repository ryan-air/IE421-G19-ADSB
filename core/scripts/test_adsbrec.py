#!/usr/bin/env python3
"""Tests for adsbrec.py. Files are built here from the layout in recording.hpp,
not with the reader's own constants. ADSB_BUILD=core/build/release also reads a
recording written by adsb-synth."""

import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adsbrec  # noqa: E402
from beast_frames import beast_frames  # noqa: E402

LONG = bytes.fromhex("8D4840D6202CC371C32CE0576098")   # DF17 identification
SHORT = bytes.fromhex("5D4840D6E1F3A4")                  # DF11
MODE_AC = bytes.fromhex("0A51")


def header(version, source=b"synthetic", flags=1, lat=418780000, lon=-876470000):
    h = b"ADSBREC1" + struct.pack("<HHIQiiiI", version, 64, 12_000_000, 1_700_000_000_000_000_000,
                                  lat, lon, 180, 7)
    h += source.ljust(16, b"\0") + struct.pack("<II", flags, 0)
    assert len(h) == 64
    return h


def record(version, rx, payload, typ=None, flags=0, line=0, signal=200, radio_ts=12345):
    typ = typ if typ is not None else {14: ord("3"), 7: ord("2"), 2: ord("1")}[len(payload)]
    r = struct.pack("<QQBBBB", rx, radio_ts, line, typ, signal, len(payload))
    if version >= 2:
        r += bytes([flags])
    return r + payload


def recording(version, records, footer=True, count=None, crc=None):
    body = b"".join(records)
    out = header(version) + body
    if footer:
        out += b"ADSBEND1" + struct.pack("<QII", len(records) if count is None else count,
                                         zlib.crc32(body) if crc is None else crc, 0)
    return out


def sample(version):
    return recording(version, [
        record(version, 100, LONG, flags=1 if version >= 2 else 0),
        record(version, 100, SHORT, flags=2 if version >= 2 else 0, line=1),
        record(version, 250, MODE_AC),
    ])


class ReadTest(unittest.TestCase):
    def test_reads_both_versions_alike(self):
        for v in (1, 2):
            with self.subTest(version=v):
                rec = adsbrec.Recording(sample(v))
                rs = list(rec)
                self.assertEqual(rec.version, v)
                self.assertEqual([r.payload for r in rs], [LONG, SHORT, MODE_AC])
                self.assertEqual([r.rx_ns for r in rs], [100, 100, 250])
                self.assertEqual([r.line for r in rs], [0, 1, 0])
                self.assertEqual([r.type for r in rs], [ord("3"), ord("2"), ord("1")])
                self.assertEqual(rs[0].radio_ts, 12345)
                self.assertEqual(rs[0].signal, 200)
                self.assertEqual([r.flags for r in rs], [1, 2, 0] if v == 2 else [0, 0, 0])
                self.assertFalse(rec.truncated)

    def test_header_fields(self):
        rec = adsbrec.Recording(sample(2))
        self.assertEqual(rec.radio_clock_hz, 12_000_000)
        self.assertEqual(rec.start_wall_ns, 1_700_000_000_000_000_000)
        self.assertEqual((rec.receiver_lat_e7, rec.receiver_lon_e7, rec.receiver_alt_m),
                         (418780000, -876470000, 180))
        self.assertAlmostEqual(rec.receiver_lon, -87.647)
        self.assertEqual(rec.receiver_id, 7)
        self.assertEqual(rec.source, "synthetic")
        self.assertTrue(rec.has_receiver_position)
        self.assertFalse(adsbrec.Recording(header(2, flags=0) + sample(2)[64:]).has_receiver_position)

    def test_empty_recording(self):
        rec = adsbrec.Recording(recording(2, []))
        self.assertEqual(list(rec), [])
        self.assertFalse(rec.truncated)

    def test_iterates_twice(self):
        rec = adsbrec.Recording(sample(2))
        self.assertEqual(list(rec), list(rec))


class RejectTest(unittest.TestCase):
    def fails(self, data, msg, **kw):
        with self.assertRaisesRegex(adsbrec.AdsbrecError, msg):
            list(adsbrec.Recording(data, **kw))

    def test_bad_magic_version_header_size(self):
        good = sample(2)
        self.fails(b"ADSBREC2" + good[8:], "not an .adsbrec")
        self.fails(good[:30], "not an .adsbrec")
        self.fails(good[:8] + struct.pack("<H", 3) + good[10:], "unsupported format version 3")
        self.fails(good[:10] + struct.pack("<H", 72) + good[12:], "bad header size")

    def test_unknown_flag_bit_even_with_a_matching_crc(self):
        self.fails(recording(2, [record(2, 1, LONG), record(2, 2, LONG, flags=4)]),
                   "corrupt record at byte 99")

    def test_length_that_does_not_match_the_type(self):
        self.fails(recording(2, [record(2, 1, SHORT, typ=ord("3"))]), "corrupt record at byte 64")
        self.fails(recording(1, [record(1, 1, b"", typ=ord("3"))]), "corrupt record")

    def test_rx_going_backwards(self):
        self.fails(recording(2, [record(2, 5, LONG), record(2, 4, LONG)]), "corrupt record at byte 99")

    def test_footer_count_and_crc(self):
        recs = [record(2, 1, LONG), record(2, 2, SHORT)]
        self.fails(recording(2, recs, count=3), "record count mismatch")
        self.fails(recording(2, recs, crc=1), "CRC mismatch")
        self.fails(recording(2, recs, footer=False), "missing footer")

    def test_version_one_file_read_as_version_two_fails(self):
        v1 = sample(1)
        self.fails(v1[:8] + struct.pack("<H", 2) + v1[10:], "corrupt record|count mismatch")

    def test_allow_truncated_stops_at_the_last_whole_record(self):
        whole = recording(2, [record(2, 1, LONG), record(2, 2, SHORT)], footer=False)
        rec = adsbrec.Recording(whole[:-3], allow_truncated=True)
        self.assertEqual([r.payload for r in rec], [LONG])
        self.assertTrue(rec.truncated)
        rec = adsbrec.Recording(recording(2, [record(2, 1, LONG)], crc=1), allow_truncated=True)
        self.assertEqual(len(list(rec)), 1)
        self.assertTrue(rec.truncated)


class CommandLineTest(unittest.TestCase):
    def run_main(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            adsbrec.main(list(args))
        return out.getvalue()

    def test_payloads_rx_and_summary(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.adsbrec"
            p.write_bytes(sample(2))
            self.assertEqual(self.run_main("--payloads", str(p)).split(),
                             [LONG.hex().upper(), SHORT.hex().upper(), MODE_AC.hex().upper()])
            self.assertEqual(self.run_main("--rx", str(p)).split(), ["100", "100", "250"])
            self.assertIn('"records": 3', self.run_main(str(p)))
            p.write_bytes(sample(2)[:-24])
            with self.assertRaises(SystemExit) as e:
                self.run_main(str(p))
            self.assertIn("missing footer", str(e.exception.code))


class BeastExportTest(unittest.TestCase):
    def run_export(self, source, dest, *args):
        script = Path(__file__).with_name("adsbrec-to-beast.py")
        return subprocess.run([sys.executable, str(script), str(source), str(dest), *args],
                              capture_output=True, text=True)

    def test_preserves_wire_fields_order_and_selected_line(self):
        data = recording(2, [
            record(2, 100, LONG, flags=1, signal=0x1A, radio_ts=0x1A1234),
            record(2, 100, SHORT, line=1),
            record(2, 250, b"\x1aQ", radio_ts=0x1A1235),
        ])
        with tempfile.TemporaryDirectory() as d:
            source, dest = Path(d) / "in.adsbrec", Path(d) / "out.beast"
            source.write_bytes(data)
            result = self.run_export(source, dest)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("1 carried upstream repair flags", result.stderr)
            self.assertEqual(beast_frames(dest.read_bytes()),
                             [(0x1A1234, LONG.hex().upper(), 26), (0x1A1235, "1A51", 200)])
            before = dest.read_bytes()
            self.assertNotEqual(self.run_export(source, dest, "--line", "1").returncode, 0)
            self.assertEqual(dest.read_bytes(), before)
            other = Path(d) / "other.beast"
            self.assertEqual(self.run_export(source, other, "--line", "1").returncode, 0)
            self.assertEqual(beast_frames(other.read_bytes()), [(12345, SHORT.hex().upper(), 200)])

    def test_rejects_missing_line_and_bad_record_without_partial_output(self):
        with tempfile.TemporaryDirectory() as d:
            source, dest = Path(d) / "in.adsbrec", Path(d) / "out.beast"
            source.write_bytes(sample(2))
            self.assertNotEqual(self.run_export(source, dest, "--line", "2").returncode, 0)
            self.assertFalse(dest.exists())
            source.write_bytes(recording(2, [record(2, 1, LONG), record(2, 2, SHORT, flags=4)]))
            self.assertIn("corrupt record", self.run_export(source, dest).stderr)
            self.assertFalse(dest.exists())


@unittest.skipUnless(os.environ.get("ADSB_BUILD"), "set ADSB_BUILD to a core build directory")
class WrittenByTheToolsTest(unittest.TestCase):
    def test_reads_what_adsb_synth_writes(self):
        synth = Path(os.environ["ADSB_BUILD"]) / "tools" / "adsb-synth"
        with tempfile.TemporaryDirectory() as d:
            out = subprocess.run([str(synth), "-o", f"{d}/s.adsbrec", "--aircraft", "20",
                                  "--duration", "10", "--seed", "3", "--receiver", "41.878,-87.647"],
                                 check=True, capture_output=True, text=True).stdout
            want = int(out.split(" records")[0].split()[-1])
            rec = adsbrec.Recording.open(f"{d}/s.adsbrec")
            rs = list(rec)
            self.assertEqual(len(rs), want)
            self.assertEqual(rec.version, 2)
            self.assertEqual(rec.receiver_lat_e7, 418780000)
            self.assertTrue(all(len(r.payload) == {ord("1"): 2, ord("2"): 7, ord("3"): 14}[r.type]
                                for r in rs))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Tests of the readsb comparison scripts (no Docker, no readsb needed).

    python3 -m unittest discover -s bench/legacy -p 'test_*.py'
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compare_fields  # noqa: E402

T0_WALL = 1_000_000_000_000
FIRST_RX = 5_000_000_000


def sbs_line(t_rx_ns, msg, hx, gs="", track=""):
    """One line of the probe's sbs.csv: wall time, then readsb's SBS fields."""
    p = ["MSG", msg, "1", "1", hx, "1", "", "", "", "", "", "", gs, track, "", "", "", "", "", "", "", "0"]
    return f"{T0_WALL + (t_rx_ns - FIRST_RX)},{','.join(p)}\n"


class CompareFields(unittest.TestCase):
    def run_compare(self, frames, sbs):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        (d / "feed.json").write_text(json.dumps({"first_rx_ns": FIRST_RX, "t0_wall_ns": T0_WALL, "speed": 1.0}))
        (d / "sbs.csv").write_text("wall_ns,line\n" + "".join(sbs))
        dec = d / "decode.jsonl"
        dec.write_text("".join(json.dumps(f) + "\n" for f in frames))
        return compare_fields.compare(d, dec)

    def test_each_readsb_line_is_compared_with_its_own_frame(self):
        # Ours decodes 100 then 200 kt, readsb prints 100 twice: the second
        # line must not reuse the first frame's 100.
        frames = [{"t": (FIRST_RX + k * 500_000_000) / 1e9, "icao": "ABCDEF", "st": "ok", "tc": 19, "sub": 1,
                   "gs": gs, "trk": 90.0, "hex": "8DABCDEF" + "0" * 20} for k, gs in enumerate((100, 200))]
        sbs = [sbs_line(FIRST_RX + k * 500_000_000 + 10_000_000, "4", "ABCDEF", gs="100", track="90") for k in range(2)]
        r = self.run_compare(frames, sbs)["ground speed"]
        self.assertEqual(r.get("agree"), 1)
        self.assertEqual(r.get("differ"), 1)

    def test_matching_frames_all_agree(self):
        frames = [{"t": (FIRST_RX + k * 500_000_000) / 1e9, "icao": "ABCDEF", "st": "ok", "tc": 19, "sub": 1,
                   "gs": 100, "trk": 90.0, "hex": "8DABCDEF" + "0" * 20} for k in range(3)]
        sbs = [sbs_line(FIRST_RX + k * 500_000_000 + 10_000_000, "4", "ABCDEF", gs="100", track="90") for k in range(3)]
        r = self.run_compare(frames, sbs)
        self.assertEqual(r["ground speed"].get("agree"), 3)
        self.assertEqual(r["track"].get("agree"), 3)

    def test_surface_speed_comes_from_the_repaired_frame(self):
        # Surface position (TC 6) with movement code 16 (3.75 kt); --fix
        # repaired frame bit 39, the movement code's 16 bit, so the frame
        # really says code 0 (no speed information: readsb prints 0).
        me = (6 << 51) | (16 << 44)
        hx = "8DABCDEF" + format(me, "014X") + "000000"
        self.assertEqual((int(hx[8:22], 16) >> 44) & 0x7F, 16)
        frame = {"t": FIRST_RX / 1e9, "icao": "ABCDEF", "st": "fixed", "tc": 6, "gs": 0.0, "hex": hx, "fixed_bit": 39}
        r = self.run_compare([frame], [sbs_line(FIRST_RX + 10_000_000, "2", "ABCDEF", gs="0")])
        self.assertEqual(r["ground speed"].get("agree"), 1)
        # Without the repair the code would read 3.75 kt and differ.
        del frame["fixed_bit"]
        r = self.run_compare([frame], [sbs_line(FIRST_RX + 10_000_000, "2", "ABCDEF", gs="0")])
        self.assertEqual(r["ground speed"].get("differ"), 1)


class ComparePositionsProtectsTheInput(unittest.TestCase):
    """compare-positions.sh deletes its output directory first: it must refuse
    when the recording is inside it (before any Docker step)."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        shutil.copy(HERE / "compare-positions.sh", self.d)
        (self.d / "out" / "positions-eve").mkdir(parents=True)
        self.rec = self.d / "out" / "positions-eve" / "eve.adsbrec"
        self.rec.write_bytes(b"recording")

    def run_script(self, rec):
        env = dict(os.environ, REC=str(rec))
        return subprocess.run(["bash", str(self.d / "compare-positions.sh")], cwd=self.d, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_a_recording_inside_the_output_directory_is_refused(self):
        p = self.run_script(self.rec)
        self.assertEqual(p.returncode, 1)
        self.assertIn("inside the output directory", p.stderr)
        self.assertEqual(self.rec.read_bytes(), b"recording")

    def test_a_symlink_into_the_output_directory_is_refused(self):
        (self.d / "elsewhere").mkdir()
        link = self.d / "elsewhere" / "eve.adsbrec"
        link.symlink_to(self.rec)
        p = self.run_script(link)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(self.rec.read_bytes(), b"recording")


if __name__ == "__main__":
    unittest.main()

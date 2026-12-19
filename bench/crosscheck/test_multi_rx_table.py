"""Tests for multi_rx_table.py (stdlib unittest; run from the repo root with
python3 -m unittest discover -s bench/crosscheck -p 'test_*.py')."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "core" / "scripts"))

import multi_rx_table as mrt  # noqa: E402
from beast_frames import encode_beast  # noqa: E402


# --- frame builders -----------------------------------------------------------
def with_parity(data, xor=0):
    return (data + (mrt.crc24(data) ^ xor).to_bytes(3, "big")).hex().upper()


def df17(icao, alt_ft=None, serial=0):
    """DF17 airborne position (TC 11) with altitude, or TC 4 identification without."""
    if alt_ft is None:
        me = (4 << 51) | serial
    else:
        n = (alt_ft + 1000) // 25
        v = ((n >> 4) << 5) | 0x10 | (n & 0xF)
        me = (11 << 51) | (v << 36) | serial
    return with_parity(bytes([0x8D]) + icao.to_bytes(3, "big") + me.to_bytes(7, "big"))


def df11(icao):
    return with_parity(bytes([0x5D]) + icao.to_bytes(3, "big"))


def ac13(alt_ft):
    n = (alt_ft + 1000) // 25
    return (((n >> 5) & 0x3F) << 7) | (((n >> 4) & 1) << 5) | 0x10 | (n & 0xF)


def df4(icao, alt_ft, fs=0):
    head = (4 << 27) | (fs << 24) | ac13(alt_ft)
    return with_parity(head.to_bytes(4, "big"), xor=icao)


def df5(icao, ident, fs=0):
    head = (5 << 27) | (fs << 24) | ident
    return with_parity(head.to_bytes(4, "big"), xor=icao)


def write_beast(path, rows):
    with open(path, "wb") as f:
        for t, h in rows:
            f.write(encode_beast(0x33 if len(h) == 28 else 0x32, round(t * 12e6) % (1 << 48), 100, bytes.fromhex(h)))


def run(raw, ref, **kw):
    return mrt.analyse(raw, ref, mrt.Params(**kw))


# --- Mode S helpers on known frames --------------------------------------------
class ModeSHelpers(unittest.TestCase):
    def test_published_vectors(self):
        self.assertEqual(mrt.df17_alt_ft("8D40621D58C382D690C8AC2863A7"), 38000)
        self.assertEqual(mrt.syndrome("8D40621D58C382D690C8AC2863A7"), 0)
        self.assertEqual(mrt.address("8D40621D58C382D690C8AC2863A7"), 0x40621D)
        self.assertEqual(mrt.address("A000083E202CC371C31DE0AA1CCF"), 0x484163)
        self.assertNotEqual(mrt.syndrome("8D40621D58C382D690C8AC2863A6"), 0)

    def test_real_replies_from_the_dec14_capture(self):
        # rx1, adsb-demod default: AP addresses equal a DF17 aircraft's, altitudes near its DF17 altitude.
        self.assertEqual(mrt.df17_alt_ft("8DAA5DC55851173D8F113E1E1E90"), 15025)
        self.assertEqual(mrt.address("02C189BDEE6582"), 0xAA5DC5)
        self.assertEqual(mrt.ac13_ft("02C189BDEE6582"), 14925)
        self.assertEqual(mrt.address("2000013628B4C5"), 0xA7DA5F)
        self.assertEqual(mrt.ac13_ft("2000013628B4C5"), 1150)
        self.assertEqual(mrt.reply_altitude("2000013628B4C5"), 1150)
        self.assertEqual(mrt.address("2800139CAD07CF"), 0x781FC3)
        self.assertEqual(mrt.id13("2800139CAD07CF"), 0o11634)
        self.assertIsNone(mrt.reply_altitude("2800139CAD07CF"))

    def test_builders_round_trip(self):
        self.assertEqual(mrt.df17_alt_ft(df17(0xABCDEF, 37025)), 37025)
        self.assertEqual(mrt.syndrome(df17(0xABCDEF, 37025)), 0)
        self.assertEqual(mrt.syndrome(df11(0x123456)), 0)
        for alt in (-1000, 1150, 14925, 38000, 50175):
            self.assertEqual(mrt.ac13_ft(df4(0x123456, alt)), alt)
            self.assertEqual(mrt.address(df4(0x123456, alt)), 0x123456)
        self.assertEqual(mrt.id13(df5(0x654321, 0o4010)), 0o4010)

    def test_no_altitude_metric_and_gillham(self):
        self.assertIsNone(mrt.ac13_ft(with_parity((4 << 27).to_bytes(4, "big"))))
        self.assertIsNone(mrt.ac13_ft(with_parity(((4 << 27) | ac13(5000) | 0x40).to_bytes(4, "big"))))
        self.assertIsNone(mrt.ac13_ft(with_parity(((4 << 27) | (ac13(5000) & ~0x10)).to_bytes(4, "big"))))
        self.assertIsNone(mrt.df17_alt_ft(df17(0x111111)))
        velocity = (19 << 51) | (0xABC << 36)   # TC 19 has other data in the altitude bits
        self.assertIsNone(mrt.df17_alt_ft(with_parity(bytes([0x8D, 1, 2, 3]) + velocity.to_bytes(7, "big"))))
        self.assertIsNotNone(mrt.df17_alt_ft(with_parity(bytes([0x8D, 1, 2, 3]) + ((18 << 51) | (0xABC << 36)).to_bytes(7, "big"))))


# --- clock, dedupe, matching ----------------------------------------------------
class ClockAndMatching(unittest.TestCase):
    def test_offset_and_ppm_recovered(self):
        a, b = -0.350345, -2.04e-6
        ref = [(i * 0.37, df17(0x400000 + i % 7, serial=i)) for i in range(800)]
        other = [(t + a + b * t, h) for t, h in ref]
        # a stray copy far from the line and a repeated payload must not count
        other.append((5.0, df17(0x7FFFFF, serial=99999)))
        ref.append((9.0, df17(0x7FFFFF, serial=99999)))
        other += [(t + a + b * t + 4e-4, h) for t, h in ref[:3]]
        fa, fb, sd, n = mrt.fit_clock(sorted(ref), sorted(other))
        self.assertAlmostEqual(fa, a, delta=1e-9)
        self.assertAlmostEqual(fb, b, delta=1e-12)
        self.assertLess(sd, 1e-9)
        self.assertEqual(n, 800 - 3)

    def test_fit_needs_common_df17(self):
        with self.assertRaises(ValueError):
            mrt.fit_clock([(0.0, df17(1, serial=1))], [(0.0, df17(2, serial=2))])

    def test_dedupe_against_last_kept_copy(self):
        h = df11(0x123456)
        rows = [(0.0, h), (30e-6, h), (60e-6, h), (80e-6, h), (200e-6, h), (210e-6, df11(0x654321))]
        self.assertEqual(mrt.dedupe(rows, 50e-6), [(0.0, h), (60e-6, h), (200e-6, h), (210e-6, df11(0x654321))])
        # exactly one window apart is a new copy (exact binary values)
        self.assertEqual(mrt.dedupe([(0.0, h), (0.5, h)], 0.5), [(0.0, h), (0.5, h)])

    def test_seen_window_is_inclusive(self):
        idx = mrt.build_index([[(1.0, "A"), (2.0, "A")]])
        self.assertTrue(mrt.seen(idx, "A", 1.00005, 50e-6 + 1e-12))
        self.assertTrue(mrt.seen(idx, "A", 1.99996, 50e-6))
        self.assertFalse(mrt.seen(idx, "A", 1.5, 50e-6))
        self.assertFalse(mrt.seen(idx, "B", 1.0, 50e-6))
        self.assertTrue(mrt.seen(idx, "A", 0.5, 0.5))   # both edges inclusive (exact binary values)
        self.assertTrue(mrt.seen(idx, "A", 2.5, 0.5))
        self.assertFalse(mrt.seen(idx, "A", 2.625, 0.5))

    def test_nearest_skips_own_copies_only_when_asked(self):
        lst = [(9.0, 1), (10.0, 2), (10.00001, 3), (10.00002, 4), (12.5, 5)]
        self.assertEqual(mrt.nearest(lst, 10.0, 30.0), (10.0, 2))
        self.assertEqual(mrt.nearest(lst, 10.0, 30.0, exclude=1e-4), (9.0, 1))
        self.assertEqual(mrt.nearest(lst, 11.0, 30.0, exclude=1e-4), (10.00002, 4))
        self.assertIsNone(mrt.nearest(lst, 50.0, 30.0))
        self.assertIsNone(mrt.nearest([], 1.0, 30.0))

    def test_confirmation_after_clock_map(self):
        # B runs 2 ppm slow and 0.3 s early: after 300 s that is 600 us, far over the window.
        a, b = -0.3, -2e-6
        A, B = [], []
        for i in range(300):
            t = float(i)
            h = df17(0x400000 + i % 5, alt_ft=10000 + 25 * i, serial=i)
            A.append((t, h))
            B.append((t + a + b * t, h))
        A.append((150.5, df11(0x400001)))                         # heard by A only
        B.append((150.5 + 40e-6 + a + b * 150.5, df11(0x400002)))  # heard by B only
        A.append((200.5, df11(0x400003)))                         # both, 40 us apart
        B.append((200.5 + 40e-6 + a + b * 200.5, df11(0x400003)))
        A.append((250.5, df11(0x400004)))                         # both, 60 us apart
        B.append((250.5 + 60e-6 + a + b * 250.5, df11(0x400004)))
        res = run({("A", "m"): sorted(A), ("B", "m"): sorted(B)}, ("A", "m"))
        ca, cb = res["counts"][("A", "m")], res["counts"][("B", "m")]
        self.assertEqual(ca["frames"], 303)
        self.assertEqual(ca["confirmed"], 301)
        self.assertEqual(cb["confirmed"], 301)
        self.assertEqual(ca["crc_known"], 2)  # 400001 and 400004 heard alone, both known
        clock = res["clock"][("B", "m")]
        self.assertAlmostEqual(clock[0], a, delta=1e-9)
        self.assertAlmostEqual(clock[1], b, delta=1e-12)

    def test_other_methods_of_the_same_receiver_do_not_confirm(self):
        h = df11(0x777777)
        base = [(float(i), df17(0x500000, serial=i)) for i in range(10)]
        raw = {("A", "x"): base + [(5.5, h)], ("A", "y"): base + [(5.5, h)], ("B", "x"): list(base)}
        res = run(raw, ("A", "x"))
        self.assertEqual(res["counts"][("A", "x")]["confirmed"], 10)
        self.assertEqual(res["counts"][("A", "y")]["confirmed"], 10)
        # but another method on the other receiver does
        raw[("B", "y")] = base + [(5.5, h)]
        res = run(raw, ("A", "x"))
        self.assertEqual(res["counts"][("A", "x")]["confirmed"], 11)


# --- alone classes ---------------------------------------------------------------
class AloneClasses(unittest.TestCase):
    KNOWN, NEW_FREQ, NEW_RARE, NOREF = 0xA00001, 0xB00002, 0xC00003, 0xD00004

    def scene(self):
        shared = []
        for i in range(60):
            shared.append((float(i), df17(self.KNOWN, alt_ft=20000, serial=i)))
            shared.append((i + 0.25, df5(self.KNOWN, 0o1234, fs=i % 2)))
        shared.append((30.5, df4(self.KNOWN, 20000, fs=1)))     # confirmed reply (control)
        shared.append((31.5, df4(self.KNOWN, 25000, fs=2)))     # confirmed but wrong (control)
        alone = [
            (10.6, df17(self.KNOWN, alt_ft=None, serial=7777)),  # CRC, known
            (11.6, df4(self.KNOWN, 20300)),                      # agrees (within 500 ft)
            (12.6, df4(self.KNOWN, 21000, fs=3)),                # disagrees
            (13.6, df5(self.KNOWN, 0o1234, fs=3)),               # identity agrees
            (14.6, df5(self.KNOWN, 0o7777)),                     # identity disagrees
            (14.9, df5(self.KNOWN, 0o1234, fs=2)),               # identity agrees
            (15.6, df4(self.NOREF, 9000)),                       # no reference: unknown address
            (95.0, df4(self.KNOWN, 20000, fs=4)),                # no reference: > 30 s from any altitude
            (16.6, with_parity(((4 << 27) | (5 << 24)).to_bytes(4, "big"), xor=self.KNOWN)),  # no altitude
        ]
        alone += [(20.6 + i, df11(self.NEW_FREQ)) for i in range(5)]
        alone += [(40.6 + i, df11(self.NEW_RARE)) for i in range(4)]
        A = sorted(shared + alone)
        B = sorted(shared)
        return {("A", "m"): A, ("B", "m"): B}

    def test_each_class(self):
        res = run(self.scene(), ("A", "m"))
        c = res["counts"][("A", "m")]
        self.assertEqual(c["confirmed"], 122)
        self.assertEqual(c["crc_known"], 1)
        self.assertEqual(c["crc_new_frequent"], 5)
        self.assertEqual(c["crc_new_rare"], 4)
        self.assertEqual(c["ap_agrees"], 3)
        self.assertEqual(c["ap_disagrees"], 2)
        self.assertEqual(c["ap_no_reference"], 3)
        self.assertEqual(c["aircraft"], 1)
        self.assertEqual(c["frames"], 122 + 1 + 5 + 4 + 3 + 2 + 3)
        b = res["counts"][("B", "m")]
        self.assertEqual((b["frames"], b["confirmed"]), (122, 122))

    def test_thresholds_are_parameters(self):
        res = run(self.scene(), ("A", "m"), rare_frames=4, alt_tol_ft=1000)
        c = res["counts"][("A", "m")]
        self.assertEqual((c["crc_new_frequent"], c["crc_new_rare"]), (9, 0))
        self.assertEqual((c["ap_agrees"], c["ap_disagrees"]), (4, 1))

    def test_control_counts_confirmed_replies_without_their_own_entry(self):
        res = run(self.scene(), ("A", "m"))
        # 30.5 agrees with the DF17 at 30 s; 31.5 (25000 ft) disagrees with the DF17 at 31 s.
        self.assertEqual(res["control"]["A"], {"agrees": 1, "disagrees": 1, "no_reference": 0})

    def test_oracle_methods_restrict_the_oracle(self):
        raw = self.scene()
        # A second method whose only confirmed frames are the DF17s: oracle from it alone
        # has no identity reference, so both DF5 frames heard alone lose their reference.
        only17 = [(t, h) for t, h in raw[("A", "m")] if mrt.downlink_format(h) == 17]
        raw[("A", "n")] = only17
        res = run(raw, ("A", "m"), oracle_methods=["n"])
        c = res["counts"][("A", "m")]
        self.assertEqual(c["ap_agrees"], 1)
        self.assertEqual(c["ap_disagrees"], 1)
        self.assertEqual(c["ap_no_reference"], 6)

    def test_aircraft_known_only_from_other_receivers_counts(self):
        x, y = 0xE00001, 0xE00002
        base = [(float(i), df17(x, serial=i)) for i in range(20)]
        yb = [(i + 0.5, df17(y, serial=100 + i)) for i in range(20)]
        raw = {("A", "m"): base + [(30.0, df11(y))], ("B", "m"): base + yb, ("C", "m"): base + yb}
        res = run(raw, ("A", "m"))
        c = res["counts"][("A", "m")]
        self.assertEqual((c["confirmed"], c["crc_known"], c["aircraft"]), (20, 1, 2))
        self.assertEqual(res["counts"][("B", "m")]["aircraft"], 2)


# --- files and command line --------------------------------------------------------
class CommandLine(unittest.TestCase):
    def test_beast_and_text_inputs_end_to_end(self):
        scene = AloneClasses().scene()
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            write_beast(tmp / "a.beast", scene[("A", "m")])
            # text form, shifted like readsb's output (+0.2 ms)
            (tmp / "b.txt").write_text("".join(f"{t + 2e-4:.9f} {h}\n" for t, h in scene[("B", "m")]))
            out = io.StringIO()
            with contextlib.redirect_stderr(out):
                rc = mrt.main([f"A:m:{tmp / 'a.beast'}", f"B:rs:{tmp / 'b.txt'}", "--ref", "A:m",
                               "--label", "m=ours", "--markdown", str(tmp / "t.md"), "--json", str(tmp / "t.json")])
            self.assertEqual(rc, 0)
            self.assertIn("A: agree 1, disagree 1", out.getvalue())
            md = (tmp / "t.md").read_text()
            self.assertIn("| ours | 140 | 122 (87.1%) | 1 | 1 | 5 | 4 | 3 | 2 | 3 |", md)
            js = json.loads((tmp / "t.json").read_text())
            rs = [c for c in js["clock"] if c["method"] == "rs"][0]
            self.assertAlmostEqual(rs["offset_s"], 2e-4, delta=1e-7)
            a = [c for c in js["counts"] if c["receiver"] == "A"][0]
            self.assertEqual((a["confirmed"], a["crc_new_rare"]), (122, 4))

    def test_negative_beast_timestamps_wrap(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.beast"
            h = df11(0x123456)
            p.write_bytes(encode_beast(0x32, (1 << 48) - 12, 0, bytes.fromhex(h))
                          + encode_beast(0x31, 5, 0, b"\x12\x34"))
            self.assertEqual(mrt.load_rows(p), [(-1e-6, h)])

    def test_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.txt"
            p.write_text(f"0.0 {df11(1)}\n")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(mrt.main([f"A:m:{p}", f"B:m:{p}", "--ref", "C:m"]), 1)
                with self.assertRaises(SystemExit):
                    mrt.main([f"A:m:{p}", "--ref", "A:m", "--oracle-methods", "zz"])
                with self.assertRaises(SystemExit):
                    mrt.main([f"A:{p}", "--ref", "A:m"])
                with self.assertRaises(SystemExit):
                    mrt.main([f"A:m:{p}", f"A:m:{p}", "--ref", "A:m"])
            p.write_text("0.0\n")
            with self.assertRaises(ValueError):
                mrt.load_rows(p)
        with self.assertRaises(ValueError):
            run({("A", "m"): [(0.0, df11(1))]}, ("A", "m"))


class DecodeDriver(unittest.TestCase):
    def test_runs_each_method_and_prints_the_table_command(self):
        import multi_rx_decode as drv
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            tools = tmp / "build" / "tools"
            tools.mkdir(parents=True)
            fake = "#!/bin/sh\necho \"$@\" > \"$(echo \"$@\" | sed 's/.*--beast //')\"\n"
            for name in ("adsb-demod", "adsb-sic"):
                (tools / name).write_text(fake)
                (tools / name).chmod(0o755)
            rec = tmp / "r.cu8"
            rec.write_bytes(b"\x7f" * 64)
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                rc = drv.main([f"a:cu8:{rec}", f"b:cu8:{rec}", "--out", str(tmp / "o"), "--build", str(tmp / "build"),
                               "--methods", "w0,sicer", "--jobs", "2"])
            self.assertEqual(rc, 0)
            self.assertIn("--weak-bits 0 --beast", (tmp / "o" / "a_w0.beast").read_text())
            self.assertIn("--erasures --beast", (tmp / "o" / "b_sicer.beast").read_text())
            cmd = out.getvalue()
            self.assertIn(f"a:w0:{tmp / 'o' / 'a_w0.beast'}", cmd)
            self.assertIn("--ref a:w0", cmd)
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    drv.main([f"a:xx:{rec}", "--out", str(tmp / "o")])
                with self.assertRaises(SystemExit):
                    drv.main([f"a:cu8:{tmp / 'missing'}", "--out", str(tmp / "o")])


if __name__ == "__main__":
    unittest.main()

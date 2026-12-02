import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


spec = importlib.util.spec_from_file_location("compare_iq", Path(__file__).with_name("compare-iq.py"))
compare_iq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare_iq)


class ComparisonTest(unittest.TestCase):
    def test_truth_scorer_loads_by_path_without_pythonpath(self):
        scorer = Path(__file__).resolve().with_name("iq-score.py")
        subprocess.run(
            [sys.executable, "-I", "-c",
             "import runpy, sys; assert runpy.run_path(sys.argv[1])['parse_beast'](b'') == []",
             str(scorer)],
            check=True,
        )

    def test_alignment_and_one_to_one_matching(self):
        anchors = {f"8D{i:026X}": [(100 * i, 64)] for i in range(1, 4)}
        reference = {**anchors, "28" + "00" * 6: [(500, 2), (530, 32), (700, 255)]}
        candidate = {payload: [(tick + 40, signal)] for payload, [(tick, signal)] in anchors.items()}
        candidate["28" + "00" * 6] = [(400, 1), (525, 1), (546, 1), (900, 1)]
        matched_reference = set()
        report = compare_iq.compare(reference, candidate, tolerance=25, matched_reference=matched_reference)
        self.assertEqual(report["alignment"]["offset_samples"], 8)
        self.assertEqual(report["matched"], 5)
        self.assertEqual(report["reference_only"], 1)
        self.assertEqual(report["candidate_only"], 2)
        self.assertEqual(report["by_df"]["5"]["reference_frames_recovered"], 2 / 3)
        self.assertEqual(report["by_readsb_signal_byte"]["128–255"]["reference_only"], 1)
        self.assertEqual(matched_reference, {(payload, 0) for payload in anchors}
                         | {("28" + "00" * 6, 0), ("28" + "00" * 6, 1)})

    def test_inconsistent_clocks_are_rejected(self):
        reference = {f"8D{i:026X}": [(100 * i, 64)] for i in range(1, 4)}
        candidate = {payload: [(tick * 2, signal)] for payload, [(tick, signal)] in reference.items()}
        with self.assertRaisesRegex(ValueError, "cannot align clocks"):
            compare_iq.compare(reference, candidate, tolerance=20)

    def test_empty_candidate_is_zero_recall(self):
        self.assertEqual(compare_iq.compare({"8D": [(100, 0)]}, {}, 20)["reference_frames_recovered"], 0)
        with self.assertRaisesRegex(ValueError, "reference emitted no frames"):
            compare_iq.compare({}, {}, 20)

    def test_beast_signal_escape_and_df_filter(self):
        long = bytes.fromhex("8D1A" + "00" * 12)
        short = bytes.fromhex("28" + "00" * 6)

        def frame(kind, payload):
            body = (26).to_bytes(6, "big") + b"\x1a" + payload
            return bytes((26, kind)) + body.replace(b"\x1a", b"\x1a\x1a")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "output.beast"
            path.write_bytes(frame(0x33, long) + frame(0x32, short))
            self.assertEqual(compare_iq.load_mode_s(path, df=17), {long.hex().upper(): [(26, 26)]})


if __name__ == "__main__":
    unittest.main()

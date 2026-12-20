"""Cross-channel and known-truth controls for DF17 recovery comparisons."""

import unittest

from recovery_comparison import align_rtl, field_delta, field_scores, synthetic_scores


class RecoveryComparisonTests(unittest.TestCase):
    def test_one_companion_cannot_confirm_two_detections(self):
        baseline = [(100, "8DABCDEF")]
        events = baseline + [(101, "8DABCDEF"), (200, "8D123456"), (300, "8D123456")]
        companion = [(101, "8DABCDEF"), (220, "8D123456"), (321, "8D123456")]
        self.assertEqual(field_delta(events, baseline, companion),
                         dict(added=3, lost=0, companion=1, unresolved=2))

    def test_distinct_rtl_and_companion_evidence(self):
        events = [(100, "8DAA0001"), (200, "8DAA0002"), (300, "8DAA0003")]
        rtl = [(220, "8DAA0001"), (200, "8DAA0002"), (421, "8DAA0003")]
        self.assertEqual(field_delta(events, [], events[:1], rtl),
                         dict(added=3, lost=0, companion=1, rtl_only=1, both=1, unresolved=1))

    def test_rtl_time_mapping_uses_separate_validation(self):
        clean = [(i * 1_000_002 + 750, str(i)) for i in range(48)]
        remote = [(i * 1_000_000, str(i)) for i in range(48)]
        aligned, report = align_rtl(clean, remote)
        self.assertEqual(report["validation_hits"], 24)
        self.assertAlmostEqual(aligned[-1][0], clean[-1][0])
        wrong = [(t + (500 if i % 2 else 0), p) for i, (t, p) in enumerate(remote)]
        with self.assertRaisesRegex(ValueError, "validation anchors"):
            align_rtl(clean, wrong)

    def test_clean_clock_alignment_and_displaced_baseline(self):
        clean = [(100, "8DAA0001"), (200, "8DAA0002"), (300, "8DAA0003")]
        replacement = (300, "8DBB0003")
        remote = [(t + 40, p) for t, p in clean + [replacement]]
        result = field_scores({"clean": clean, "ordinary": clean[:2] + [replacement]}, remote)
        self.assertEqual(result["offset_ticks"], -40)
        self.assertEqual(result["results"]["ordinary"]["vs_clean"],
                         dict(added=1, lost=1, companion=1, unresolved=0))

    def test_truth_hits_follow_individual_transmissions(self):
        annotations = [{"adsb:hex": "8DAA0001", "adsb:sample_pos": pos,
                        "adsb:snr_db": 12, "adsb:collided": False} for pos in (100, 200)]
        events = {"clean": [(500, "8DAA0001")],
                  "ordinary": [(500, "8DAA0002"), (1000, "8DAA0001")]}
        row = synthetic_scores(events, annotations)["results"]["ordinary"]
        self.assertEqual(row["vs_clean"], dict(added=1, lost=1))
        self.assertEqual(row["matched"], 1)
        self.assertEqual(row["unmatched"], 1)


if __name__ == "__main__":
    unittest.main()

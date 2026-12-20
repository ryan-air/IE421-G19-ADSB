import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from summarize_batch import summarize


def event(channels, beam):
    return dict(decodedChannels=channels, channelSnrDb=[8, 10], beamSnrDb=beam)


def receiver(clean):
    def row(count, ref, added, lost):
        return {"df17": count, "vs_" + ref: dict(added=added, lost=lost, companion=1, unresolved=added-1)}
    return dict(results=dict(clean=dict(df17=clean), ordinary=row(clean+2, "clean", 2, 0),
                             legacy=row(clean+3, "ordinary", 1, 0),
                             fallback=row(clean+5, "legacy", 2, 0), sic=row(clean+6, "legacy", 4, 1)))


class BatchSummaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for kind in ("beam", "phase", "recovery"):
            (self.root / kind).mkdir()

    def window(self, i, tracks, phase_errors=(80, 60, 100)):
        stamp = f"20261209T08{i:02d}00.000"
        prefix = f"20261209T080000_{stamp}_20261209T08{i+1:02d}00"
        hashes = [f"{n:064x}" for n in (2*i, 2*i+1)]
        beam = dict(schema="adsb-recording-rf-v1", inputs=hashes, decoderSha256="f"*64,
                    rate=2400000, samples=[144000000]*2, formats=["sc16q11"]*2,
                    tracks={key: dict(events=events) for key, events in tracks.items()})
        recovery = dict(sha256=hashes, files=[prefix+"_rx1.dat", prefix+"_rx2.dat"],
                        sample_count=144000000, sample_rate_hz=2400000, format="sc16q11", start_s=0,
                        rx1=receiver(10), rx2=receiver(20))
        phase = dict(validationInputs=hashes, trainingInputs=["a"*64, "b"*64])
        if phase_errors:
            constant, level, free = phase_errors
            models = {name: dict(constantMedianOfAircraftDeg=constant, medianOfAircraftDeg=angle)
                      for name, angle in (("levelNominal", level), ("freeTilt", free))}
            phase.update(testAircraft=2, testBursts=17, models=models)
        else:
            phase["unscored"] = "too few shared bursts"
        for kind, report in (("beam", beam), ("phase", phase), ("recovery", recovery)):
            (self.root / kind / f"{stamp}.json").write_text(json.dumps(report))
        return stamp

    def test_pool_replies_and_addresses_but_score_phase_by_window(self):
        self.window(1, {"AA0001": [event([1], 9), event([1, 2], 10), event([2], 11)]})
        self.window(2, {"AA0001": [event([1, 2], 20)], "AA0002": [event([1], None)]}, (70, 90, 60))
        result, rows = summarize(self.root, 2)
        self.assertEqual(result["rf"], dict(aircraft=2, positioned=0, union=5, rx1=4, rx2=3, both=2,
                                            valid_triples=4, positive=2, positive_pct=50, median_gain_db=0.5))
        self.assertEqual(result["recovery"]["rx2"]["sic"],
                         dict(df17=52, added=8, companion=2, unresolved=6, lost=2))
        self.assertEqual(rows[0]["rx1_fallback_df17"], 15)
        self.assertEqual(result["phase"]["level_median_deg"], 75)
        self.assertEqual(result["phase"]["level_wins"], 1)
        self.assertEqual(result["phase"]["free_wins"], 1)
        self.assertEqual(result["seconds"], 120)

    def test_distinct_fixes_and_decoder_cross_check(self):
        for i in (1, 2):
            stamp = self.window(i, {"AA0001": [event([1, 2], 10)] * 10 + [event([2], 11)] * 10})
            path = self.root / "beam" / f"{stamp}.json"
            report = json.loads(path.read_text())
            report["tracks"]["AA0001"]["fixes"] = [[1, 42, -88, 150]]
            report["timing"] = dict(rx2DelaySamples=i-1, anchors=22)
            if i == 2:
                report["tracks"]["AA0001"]["events"].pop()
            path.write_text(json.dumps(report))
        result, rows = summarize(self.root)
        self.assertEqual(result["rf"]["positioned"], 1)
        self.assertEqual(result["checks"], dict(clean_count_mismatches=[stamp], zero_delay_windows=1))
        self.assertEqual(rows[1]["rx2_clean_minus_rf"], 1)

    def test_cli_reports_missing_windows_and_unavailable_measurements(self):
        stamp = self.window(1, {"AA0001": [event([1], None)]}, None)
        (self.root / "beam" / "pending.json").write_text("{}")
        output = self.root / "rows.csv"
        script = Path(__file__).with_name("summarize_batch.py")
        run = subprocess.run([sys.executable, script, self.root, "--csv", output],
                             capture_output=True, text=True, check=True)
        result = json.loads(run.stdout)
        self.assertEqual(result["incomplete"], {"pending": ["recovery", "phase"]})
        self.assertIsNone(result["rf"]["median_gain_db"])
        self.assertIsNone(result["phase"]["level_median_deg"])
        with output.open(newline="") as source:
            [row] = list(csv.DictReader(source))
            self.assertEqual(row["timestamp"], stamp)
            self.assertEqual(row["phase_skip"], "too few shared bursts")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            summarize(self.root, 2)

    def test_reject_swapped_or_reused_inputs(self):
        self.window(1, {})
        stamp = self.window(2, {})
        fields = (("recovery", "sha256"), ("phase", "validationInputs"), ("beam", "inputs"))
        for kind, field in fields:
            path = self.root / kind / f"{stamp}.json"
            data = json.loads(path.read_text())
            path.write_text(json.dumps({**data, field: data[field][::-1]}))
            with self.assertRaisesRegex(ValueError, "ordered"):
                summarize(self.root)
            path.write_text(json.dumps(data))
        for kind, field in fields:
            path = self.root / kind / f"{stamp}.json"
            data = json.loads(path.read_text())
            path.write_text(json.dumps({**data, field: [f"{n:064x}" for n in (2, 3)]}))
        with self.assertRaisesRegex(ValueError, "repeated IQ"):
            summarize(self.root)

    def test_reject_changed_reference_report_with_same_training_iq(self):
        for i in (1, 2):
            stamp = self.window(i, {})
            path = self.root / "phase" / f"{stamp}.json"
            data = json.loads(path.read_text())
            path.write_text(json.dumps({**data, "trainingReportSha256": str(i) * 64}))
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            summarize(self.root)

    def test_reject_mislabeled_capture_and_inconsistent_recovery(self):
        stamp = self.window(1, {})
        path = self.root / "recovery" / f"{stamp}.json"
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, "files": data["files"][::-1]}))
        with self.assertRaisesRegex(ValueError, "receiver order"):
            summarize(self.root)
        data["rx1"]["results"]["sic"]["vs_legacy"]["added"] += 1
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "inconsistent sic"):
            summarize(self.root)

    def test_reject_overlapping_windows_even_with_distinct_hashes(self):
        first = self.window(1, {})
        self.window(2, {})
        path = self.root / "recovery" / f"{first}.json"
        path.write_text(path.read_text().replace("T080200_", "T080200.1_"))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            summarize(self.root)


if __name__ == "__main__":
    unittest.main()

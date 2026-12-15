"""Check that the offline beam scan adds real matches on the documented fixtures."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(os.environ.get("ADSB_BUILD"), "Set ADSB_BUILD to a CMake build directory")
class ScenarioTest(unittest.TestCase):
    def test_traffic_and_noise(self):
        tools = Path(os.environ["ADSB_BUILD"]).resolve() / "tools"
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "results"
            subprocess.run([sys.executable, Path(__file__).with_name("run.py"), tools, output],
                           check=True, timeout=300)
            rows = json.loads((output / "summary.json").read_text())
        self.assertCountEqual([r["case"] for r in rows],
                              ["equal", "equal", "impaired", "noise", "noise", "noise"])
        for row in rows:
            with self.subTest(seed=row["seed"]):
                streams = row["streams"]
                combined = streams["all"]
                self.assertEqual(combined["unmatched"], 0)
                if row["case"] == "noise":
                    self.assertEqual((row["truth"], combined["correct"]), (0, 0))
                else:
                    baseline = streams["ab_magnitude"]["correct"]
                    self.assertGreater(baseline, 0)
                    self.assertLessEqual(combined["correct"], row["truth"])
                    self.assertGreater(combined["correct"], baseline)

"""Run the two introductory Workbench experiments with real release tools."""

import filecmp
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from server import App, PRESETS, fixture


@unittest.skipUnless(os.environ.get("ADSB_BUILD"), "Set ADSB_BUILD to a CMake build directory")
class PresetTest(unittest.TestCase):
    def wait_for_run(self, app, run):
        deadline = time.monotonic() + 90
        while True:
            with app.lock:
                state = app.runs[run].copy()
            if state["status"] != "running":
                break
            self.assertLess(time.monotonic(), deadline, state["stage"])
            time.sleep(0.05)
        self.assertEqual(state["status"], "ready", state["stage"])
        self.assertEqual(state["notes"], [])
        return state

    def test_generate_decode_and_replay(self):
        build = Path(os.environ["ADSB_BUILD"]).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            app = App(build, Path(tmp), readsb=None)
            for name, expected in (("Scheduled collisions", 6), ("Radio horizon", 7)):
                with self.subTest(preset=name):
                    run = app.start(PRESETS[name] | {"schedule": fixture()})
                    state = self.wait_for_run(app, run)
                    score = state["scores"]["C++"]
                    self.assertEqual((score["matched"], score["truth"], score["unmatched"]),
                                     (expected, 9, 0))
                    self.assertNotIn("settings.json", state["files"])
                    self.assertFalse((Path(tmp) / run / "settings.json").exists())
                    self.assertIn("schedule.csv", state["files"])
                    self.assertIn("scenario.adsbrec", state["files"])
                    subprocess.run([build / "tools/adsb-replay", Path(tmp) / run / "scenario.adsbrec"],
                                   check=True, timeout=15)

    def test_import_preserves_samples_and_can_decode_without_truth(self):
        build = Path(os.environ["ADSB_BUILD"]).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            app = App(build, Path(tmp), readsb=None)
            original = app.start(PRESETS["Scheduled collisions"] | {"schedule": fixture()})
            baseline = self.wait_for_run(app, original)
            folder = Path(tmp) / original
            data = folder / "scenario.sigmf-data"
            meta = (folder / "scenario.sigmf-meta").read_bytes()
            with data.open("rb") as stream:
                run = app.import_recording(meta, stream, data.stat().st_size, {"retry": True})
            imported = self.wait_for_run(app, run)
            self.assertEqual(imported["generator"], "import")
            self.assertEqual(imported["scores"]["C++"], baseline["scores"]["C++"])
            self.assertIn("C++ timing retry", imported["scores"])
            self.assertNotIn("settings.json", imported["files"])
            for name in ("scenario.sigmf-meta", "scenario.sigmf-data", "cpp.beast", "cpp.json"):
                self.assertTrue(filecmp.cmp(folder / name, Path(tmp) / run / name, shallow=False))
            subprocess.run([build / "tools/adsb-replay", Path(tmp) / run / "scenario.adsbrec"],
                           check=True, timeout=15, capture_output=True)

            info = json.loads(meta)["global"]
            raw = json.dumps({"global": {k: info[k] for k in ("core:datatype", "core:sample_rate")}}).encode()
            with data.open("rb") as stream:
                run = app.import_recording(raw, stream, data.stat().st_size, {})
            result = self.wait_for_run(app, run)
            self.assertFalse(result["truth"])
            self.assertEqual(result["scores"]["C++"], {"decoded": 6})
            self.assertNotIn("cpp.json", result["files"])
            self.assertIn("scenario.adsbrec", result["files"])
            with self.assertRaisesRegex(ValueError, "truth"):
                app.import_matlab(run, (folder / "cpp.beast").read_bytes())

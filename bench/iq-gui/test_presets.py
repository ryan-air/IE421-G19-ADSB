"""Run the two introductory Workbench experiments with real release tools."""

import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from server import App, PRESETS, fixture


@unittest.skipUnless(os.environ.get("ADSB_BUILD"), "Set ADSB_BUILD to a CMake build directory")
class PresetTest(unittest.TestCase):
    def test_generate_decode_and_replay(self):
        build = Path(os.environ["ADSB_BUILD"]).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            app = App(build, Path(tmp), readsb=None)
            for name, expected in (("Scheduled collisions", 6), ("Radio horizon", 7)):
                with self.subTest(preset=name):
                    run = app.start(PRESETS[name] | {"schedule": fixture()})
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
                    score = state["scores"]["C++"]
                    self.assertEqual((score["matched"], score["truth"], score["unmatched"]),
                                     (expected, 9, 0))
                    self.assertIn("scenario.adsbrec", state["files"])
                    subprocess.run([build / "tools/adsb-replay", Path(tmp) / run / "scenario.adsbrec"],
                                   check=True, timeout=15)

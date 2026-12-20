"""Ensure simulator and recorded clips exercise the same measurement interval."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from contextlib import redirect_stderr
from io import StringIO

import check_simulator


class SimulatorWindowTest(unittest.TestCase):
    def test_extra_arrivals_are_excluded_and_short_inputs_are_rejected(self):
        def generate(command, **_):
            path = command[command.index("--data") + 1]
            path.write_bytes(b"X" * 120 + b"late")

        def measure_clip(tools, path, fmt, receiver):
            self.assertEqual(path.read_bytes(), b"X" * 120)
            return {}

        with TemporaryDirectory() as tmp, patch.object(check_simulator, "BYTES_PER_SECOND", 4):
            work = Path(tmp)
            with redirect_stderr(StringIO()), patch("check_simulator.subprocess.run", side_effect=generate), \
                    patch("check_simulator.measure", side_effect=measure_clip):
                rows = check_simulator.scenes(work, work)
            self.assertCountEqual([(row["source"], row["seed"]) for row in rows],
                                  [(source, seed) for seed in (421, 422, 423)
                                   for source in ("default", "calibrated")])
            short = work / "short.sc16"
            short.write_bytes(b"X" * 119)
            with self.assertRaisesRegex(ValueError, "incomplete"):
                check_simulator.measure(work, short, "sc16q11", "0,0,180")

    def test_offsets_count_samples_from_recording_start(self):
        with TemporaryDirectory() as tmp, patch.object(check_simulator, "BYTES_PER_SECOND", 4):
            work = Path(tmp)
            raw = work / "capture.dat"
            original = b"".join(second.to_bytes(4, "little") for second in range(270))
            raw.write_bytes(original)

            def check_window(tools, clip, fmt, receiver):
                block = clip.read_bytes()
                start = int.from_bytes(block[:4], "little")
                self.assertEqual(block, original[start * 4:(start + 30) * 4])
                return {"start": start}

            with redirect_stderr(StringIO()), patch("check_simulator.measure", side_effect=check_window):
                rows = check_simulator.recordings(work, "rx1", raw, work, "0,0,180")
            self.assertEqual([row["start"] for row in rows], [120, 180, 240])
            self.assertEqual(raw.read_bytes(), original)

"""Local ledger checks with synthetic four-byte files. No Box access."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


@unittest.skipIf(sys.platform == "win32", "The ledger uses POSIX file locks")
class LedgerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.catalog = self.root / "catalog.json"
        self.pair = [
            {"id": str(i), "folder_id": "9", "size": 4,
             "sha1": hashlib.sha1(b"data").hexdigest(),
             "name": f"20261209T000000_20261209T000001_20261209T000002_rx{i}.dat"}
            for i in (1, 2)
        ]
        self.catalog.write_text(json.dumps(self.pair))

    def command(self, *args, error=None):
        script = Path(__file__).with_name("box-rx-pull.py")
        result = subprocess.run([sys.executable, script, "--state-dir", self.root / "ledger", *args],
                                capture_output=True, text=True, timeout=10)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_claim_resume_and_verify(self):
        self.assertEqual(self.command("plan", self.catalog, self.root)["bytes_queued"], 8)
        self.assertEqual(self.command("next")["item"]["id"], "1")
        self.assertIn("blocked", self.command("next"))
        self.command("plan", self.catalog, self.root, error="already in progress")
        self.command("release", "1")
        first = self.root / self.pair[0]["name"]
        first.write_bytes(b"oops")
        self.command("next", error="SHA-1 mismatch")
        self.assertEqual(self.command("status")["pending_streams"], 2)
        first.write_bytes(b"data")
        self.assertEqual(self.command("next")["item"]["id"], "2")
        second = self.root / "renamed.dat"
        second.write_bytes(b"data")
        self.command("record", "2", second)
        self.assertIsNone(self.command("next")["item"])
        self.assertEqual(self.command("status")["retained_bytes"], 8)

    def test_batch_budget(self):
        self.command("plan", self.catalog, self.root, "--limit-bytes", "0", error="positive")
        self.assertEqual(self.command("plan", self.catalog, self.root, "--limit-bytes", "7")["items"], [])
        self.command("plan", self.catalog, self.root, "--limit-bytes", "50000000000")
        self.assertEqual(self.command("status")["limit_bytes"], 50_000_000_000)
        self.assertEqual(self.command("next")["item"]["id"], "1")
        for item in self.pair:
            (self.root / item["name"]).write_bytes(b"data")
        self.assertIsNone(self.command("next")["item"])
        extra = [dict(item, id=str(i + 3), name=item["name"].replace("000002", "000003"))
                 for i, item in enumerate(self.pair)]
        self.catalog.write_text(json.dumps(extra))
        self.assertEqual(self.command("plan", self.catalog, self.root, "--limit-bytes", "15")["items"], [])
        self.command("plan", self.catalog, self.root)
        self.assertEqual(self.command("status")["limit_bytes"], 10_000_000_000)

    def test_archive_and_folder_pairing(self):
        archive = self.root / "old.zip"
        with ZipFile(archive, "w") as output:
            output.writestr(self.pair[0]["name"], b"data")
        self.command("seed-zip", self.catalog, archive)
        self.pair[1]["folder_id"] = "10"
        self.catalog.write_text(json.dumps(self.pair))
        self.assertEqual(self.command("plan", self.catalog, self.root)["items"], [])
        self.pair[1]["folder_id"] = "9"
        self.catalog.write_text(json.dumps(self.pair))
        self.assertEqual(self.command("plan", self.catalog, self.root)["items"], self.pair[1:])
        self.command("seed-zip", self.catalog, archive, error="reserved batch")

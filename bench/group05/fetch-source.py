#!/usr/bin/env python3
"""Retrieve the pinned Group 05 source and fallback model using Box ZIP ranges."""

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

URL = (
    "https://uofi.app.box.com/index.php?rm=box_download_shared_file"
    "&shared_name=qqd16fa4m19wyxwuj3we8ispogu9pxbg&file_id=f_2655622873590"
)
SIZE = 2594405379
PREFIX = "group_05_project-main/"
RANGES = ((2594274307, SIZE - 1), (2540986215, 2540995295),
          (2541250247, 2541276061), (2541276137, 2541797548), (2594401332, 2594402260))
FILES = (
    "README.md", "final-report.md", "package.json", "package-lock.json", "requirements.txt",
    "server.js", "public/index.html", "public/config-fetch.js", "public/atc_collision_tracker.js",
    "public/backend.py", "public/models/cargo.glb",
)
RENDERER_HASH = "90247ce45184f9403def6983dea2eb14eeedb8a5fa7264ba99d4a5bf0955547a"


def fetch(destination):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        archive = p / "ranges.zip"
        with archive.open("wb") as f:
            for start, end in RANGES:
                subprocess.run(["curl", "-fLsS", "--max-time", "60", "--max-filesize", str(end - start + 1),
                                "--range", f"{start}-{end}", "-D", str(p / "headers"),
                                "-o", str(p / "range"), URL], check=True)
                headers = (p / "headers").read_text()
                data = (p / "range").read_bytes()
                if not re.search(rf"^content-range: bytes {start}-{end}/{SIZE}\s*$", headers, re.I | re.M):
                    raise ValueError("Box did not return the pinned archive range")
                if len(data) != end - start + 1:
                    raise ValueError("incomplete Box range")
                f.seek(start)
                f.write(data)
        with zipfile.ZipFile(archive) as z:
            items = {}
            for name in FILES:
                info = z.getinfo(PREFIX + name)
                if info.file_size > 650_000:
                    raise ValueError(f"unexpected archive entry size: {name}")
                items[name] = z.read(info)  # also checks the ZIP CRC
            digest = {name: hashlib.sha256(data).hexdigest() for name, data in items.items()}
            if digest["public/atc_collision_tracker.js"] != RENDERER_HASH:
                raise ValueError("unexpected Group 05 renderer revision")
    destination.mkdir()
    for name, data in items.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (destination / "SHA256SUMS").write_text("".join(f"{sha}  {name}\n" for name, sha in digest.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new directory outside this repository")
    args = parser.parse_args()
    try:
        fetch(args.destination)
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile, KeyError) as exc:
        parser.exit(1, f"Group 05 download: {exc}\n")


if __name__ == "__main__":
    main()

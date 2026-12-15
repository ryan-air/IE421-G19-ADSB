#!/usr/bin/env python3
"""Export one receiver line from an .adsbrec file for offline Beast ingestion."""

import argparse
import os
import sys
import tempfile
from pathlib import Path

from adsbrec import AdsbrecError, Recording
from beast_frames import encode_beast


def export(recording, output, line):
    if recording.radio_clock_hz != 12_000_000:
        raise AdsbrecError("Beast requires original 12 MHz radio ticks")
    count = repaired = 0
    out = tempfile.NamedTemporaryFile(dir=output.parent, prefix=".beast-", delete=False)
    try:
        with out:
            for frame in recording:
                if frame.line != line:
                    continue
                if frame.radio_ts >= 1 << 48:
                    raise AdsbrecError("radio tick does not fit the 48-bit Beast counter")
                out.write(encode_beast(frame.type, frame.radio_ts, frame.signal, frame.payload))
                count += 1
                repaired += bool(frame.flags)
            if count == 0:
                raise AdsbrecError(f"no frames on receiver line {line}")
        os.link(out.name, output)
    finally:
        Path(out.name).unlink()
    return count, repaired


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("output", type=Path, help="new Beast output file")
    parser.add_argument("--line", type=int, choices=range(256), default=0, metavar="N",
                        help="receiver line to export (default 0)")
    args = parser.parse_args()
    try:
        count, repaired = export(Recording.open(args.recording), args.output, args.line)
    except (AdsbrecError, OSError) as exc:
        parser.exit(1, f"adsbrec-to-beast: {exc}\n")
    print(f"Exported {count} frames on line {args.line}; {repaired} carried upstream repair flags "
          "that Beast cannot represent.", file=sys.stderr)


if __name__ == "__main__":
    main()

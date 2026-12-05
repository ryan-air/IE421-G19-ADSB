#!/usr/bin/env python3
"""Reader for .adsbrec recordings (core/include/adsb/record/recording.hpp).

The one Python reader the scripts share, so a format change is made here and
nowhere else. It applies the same checks as the C++ RecordingReader: magic,
format version 1 or 2, header size, per record a payload length that matches
the Beast type, non-decreasing rx_ns and (version 2) no unknown flag bits, and
the footer's record count and CRC-32. Header, footer and CRC are checked when
the file is opened; records are checked while they are read, and the count
when the last one has been read.

    from adsbrec import Recording
    rec = Recording.open("x.adsbrec")
    for r in rec:          # Record(rx_ns, radio_ts, line, type, signal, flags, payload)
        ...

Command line (used by the shell checks):
    adsbrec.py FILE              header summary as JSON
    adsbrec.py --payloads FILE   payload of every record as upper-case hex, one per line
    adsbrec.py --rx FILE         rx_ns of every record, one per line
"""

import argparse
import collections
import json
import struct
import sys
import zlib

MAGIC = b"ADSBREC1"
END_MAGIC = b"ADSBEND1"
HEADER_SIZE = 64
FOOTER_SIZE = 24
RECORD_FIXED = {1: 20, 2: 21}  # version 2 adds a flags byte at @20
PAYLOAD_LEN = {ord("1"): 2, ord("2"): 7, ord("3"): 14}

# Record flags (version 2; always 0 when read from version 1).
REPAIRED = 1        # one bit repaired upstream (demodulator --fix)
BITS_FLIPPED = 2    # weak bits flipped upstream (demodulator --weak-bits)
KNOWN_FLAGS = REPAIRED | BITS_FLIPPED

Record = collections.namedtuple("Record", "rx_ns radio_ts line type signal flags payload")


class AdsbrecError(ValueError):
    """The file is not a readable .adsbrec recording."""


class Recording:
    """A recording held in memory. Iterating yields Record tuples in file order."""

    def __init__(self, data, name="<bytes>", allow_truncated=False):
        self.name = name
        self._data = data = bytes(data)
        if len(data) < HEADER_SIZE or data[:8] != MAGIC:
            raise AdsbrecError(f"{name}: not an .adsbrec file")
        self.version = struct.unpack_from("<H", data, 8)[0]
        if self.version not in RECORD_FIXED:
            raise AdsbrecError(f"{name}: unsupported format version {self.version}")
        if struct.unpack_from("<H", data, 10)[0] != HEADER_SIZE:
            raise AdsbrecError(f"{name}: bad header size")
        self._fixed = RECORD_FIXED[self.version]
        (self.radio_clock_hz, self.start_wall_ns, self.receiver_lat_e7, self.receiver_lon_e7,
         self.receiver_alt_m, self.receiver_id) = struct.unpack_from("<IQiiiI", data, 12)
        self.source = data[40:56].split(b"\0", 1)[0].decode("utf-8", "replace")
        self.header_flags = struct.unpack_from("<I", data, 56)[0]
        self.has_receiver_position = bool(self.header_flags & 1)

        self._body_end = len(data)
        self._footer_count = None
        if len(data) >= HEADER_SIZE + FOOTER_SIZE and data[-FOOTER_SIZE:-FOOTER_SIZE + 8] == END_MAGIC:
            count, crc = struct.unpack_from("<QI", data, len(data) - FOOTER_SIZE + 8)
            body_end = len(data) - FOOTER_SIZE
            if zlib.crc32(memoryview(data)[HEADER_SIZE:body_end]) == crc:
                self._body_end, self._footer_count = body_end, count
            elif not allow_truncated:
                raise AdsbrecError(f"{name}: CRC mismatch")
            else:
                self._body_end = body_end
        elif not allow_truncated:
            raise AdsbrecError(f"{name}: missing footer (recording incomplete; use allow_truncated)")
        self.allow_truncated = allow_truncated
        self.truncated = None  # known once every record has been read

    @classmethod
    def open(cls, path, allow_truncated=False):
        with open(path, "rb") as f:
            return cls(f.read(), str(path), allow_truncated)

    @property
    def receiver_lat(self):
        return self.receiver_lat_e7 / 1e7

    @property
    def receiver_lon(self):
        return self.receiver_lon_e7 / 1e7

    def info(self):
        return {"version": self.version, "radio_clock_hz": self.radio_clock_hz,
                "start_wall_ns": self.start_wall_ns, "receiver_lat_e7": self.receiver_lat_e7,
                "receiver_lon_e7": self.receiver_lon_e7, "receiver_alt_m": self.receiver_alt_m,
                "receiver_id": self.receiver_id, "source": self.source,
                "has_receiver_position": self.has_receiver_position}

    def __iter__(self):
        data, fixed, end = self._data, self._fixed, self._body_end
        pos, n, last_rx = HEADER_SIZE, 0, 0
        while end - pos >= fixed:
            rx, radio_ts, line, typ, signal, ln = struct.unpack_from("<QQBBBB", data, pos)
            flags = data[pos + 20] if fixed == 21 else 0
            if (PAYLOAD_LEN.get(typ) != ln or end - pos < fixed + ln
                    or (n and rx < last_rx) or flags & ~KNOWN_FLAGS):
                break
            yield Record(rx, radio_ts, line, typ, signal, flags, data[pos + fixed:pos + fixed + ln])
            last_rx = rx
            pos += fixed + ln
            n += 1
        complete = self._footer_count is not None and pos == end and n == self._footer_count
        self.truncated = not complete
        if complete or self.allow_truncated:
            return
        if pos != end:
            raise AdsbrecError(f"{self.name}: corrupt record at byte {pos}")
        raise AdsbrecError(f"{self.name}: record count mismatch")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Print an .adsbrec recording's header or records.")
    ap.add_argument("file")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--payloads", action="store_true", help="payload hex of every record")
    what.add_argument("--rx", action="store_true", help="rx_ns of every record")
    ap.add_argument("--allow-truncated", action="store_true")
    a = ap.parse_args(argv)
    try:
        rec = Recording.open(a.file, a.allow_truncated)
        if a.payloads:
            sys.stdout.writelines(r.payload.hex().upper() + "\n" for r in rec)
        elif a.rx:
            sys.stdout.writelines(f"{r.rx_ns}\n" for r in rec)
        else:
            info = rec.info()
            info["records"] = sum(1 for _ in rec)
            info["truncated"] = rec.truncated
            print(json.dumps(info))
    except (AdsbrecError, OSError) as e:
        sys.exit(f"adsbrec: {e}")


if __name__ == "__main__":
    main()

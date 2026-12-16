# Check a replay stream

From the repository root, run with Node.js 22 or newer. INPUT is a private file produced by adsb-replay --out, optionally gzip compressed with a .gz suffix. Raw Beast and network datagrams are different formats.

```bash
node --test bench/aircraft/stream_wire.test.mjs
node bench/aircraft/stream_wire.mjs "$INPUT"
```

The checker reads little-endian length prefixes across chunk boundaries, validates v1 update and deletion headers, and checks byte equality after a round trip through the project's generated JavaScript codecs. An empty or deletion-only input, partial record, unsupported header or corrupt gzip fails the command. This checks representation, not physical correctness. There is no per-record checksum in this format.

JSON output counts updates, deletions, position changes and unique numeric addresses separately for ICAO and non-ICAO messages. Address counts do not imply unique physical aircraft. Time is in milliseconds. Peak resident memory is in KiB. The parser retains a single unfinished record between chunks. The optional address profile used by the CLI also holds a set per address namespace.

Codex assisted with implementation, tests and documentation. The existing generated codecs remain unchanged.

Run `python3 bench/aircraft/wire_compare.py "$INPUT"` for a timed generated-codec roundtrip, semantic checks using decoded fields and equivalent direct v1 byte reads. Compare the two counter sets. Review reserved bits, time reversals, coordinate ranges, orphan deletions and optional air-data flags. A mid-track start can create orphan deletions. The SIL supplement (bit 2) indicates per-sample probability and is counted separately. A direct scan of 30,685,233 Chicago records took 59.04 seconds and found 2,435 per-sample values with no flagged violations. Direct reads depend on the exact schema. Keep the generated codec as the reference when it changes.

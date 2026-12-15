#!/usr/bin/env python3
"""Verify a small Group 24 conversion fixture with one continuous Beast clock."""

import argparse
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from beast_frames import beast_frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("beast", type=Path)
    parser.add_argument("parquet", type=Path, help="converter output directory")
    parser.add_argument("--start", required=True, help="UTC first-frame time passed to beast2parquet")
    parser.add_argument("--expected-drops", type=int, default=0)
    parser.add_argument("--dsn", help="also check the loaded rows in a disposable PostgreSQL database")
    args = parser.parse_args()

    start_ns = pa.scalar(args.start).cast(pa.timestamp("ns", "UTC")).cast(pa.int64()).as_py()
    frames = beast_frames(args.beast.read_bytes())
    if not frames:
        parser.error("empty Beast fixture")
    first_tick = latest_tick = frames[0][0]

    expected = []
    for tick, hex_payload, signal in frames:
        if latest_tick - tick > 12_000_000:
            parser.error("fixture must use a continuous clock without resets or wraps")
        latest_tick = max(latest_tick, tick)
        t_ns = start_ns + latest_tick * 250 // 3 - first_tick * 250 // 3
        expected.append((tick, signal, bytes.fromhex(hex_payload), t_ns))

    columns = ["msg_id", "icao", "ticks", "signal", "raw", "t"]
    table = pq.read_table(args.parquet / "messages.parquet", columns=columns)
    actual = zip(*(table[name].to_pylist() for name in columns[:-1]), table["t"].cast(pa.int64()).to_pylist())
    rows = list(actual)
    if not rows or len(expected) - len(rows) != args.expected_drops:
        raise SystemExit(f"unexpected counts: {len(expected)} wire frames, {len(rows)} Parquet rows")
    wire = iter(expected)
    for ordinal, (msg_id, icao, tick, signal, raw, t_ns) in enumerate(rows, start=1):
        if msg_id != ordinal or (tick, signal, raw, t_ns) not in wire:
            raise SystemExit(f"ordered Beast-to-Parquet comparison failed at msg_id {msg_id}")
        if len(raw) == 14 and raw[0] >> 3 == 17 and icao != int.from_bytes(raw[1:4], "big"):
            raise SystemExit(f"incorrect DF17 ICAO at msg_id {msg_id}")
    print(f"Verified {len(rows)} ordered Parquet rows ({args.expected_drops} expected drops).")

    if args.dsn:
        import psycopg2

        with psycopg2.connect(args.dsn) as conn, conn.cursor() as cur:
            cur.execute("SELECT msg_id, icao, ticks, signal, encode(raw, 'hex'), "
                        "(extract(epoch FROM t) * 1000000)::bigint FROM adsb.messages ORDER BY msg_id")
            wanted = [(msg_id, icao, tick, signal, raw.hex(), t_ns // 1000)
                      for msg_id, icao, tick, signal, raw, t_ns in rows]
            if cur.fetchall() != wanted:
                raise SystemExit("PostgreSQL rows differ from Parquet at PostgreSQL timestamp precision")
        print(f"Verified {len(rows)} PostgreSQL rows.")


if __name__ == "__main__":
    main()

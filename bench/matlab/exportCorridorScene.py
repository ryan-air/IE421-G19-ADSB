#!/usr/bin/env python3
"""Export observed DF17 tracks for a MATLAB corridor replay."""

import argparse
from bisect import bisect_left
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "scripts"))
from beast_frames import beast_frames

BEAST_RATE = 12_000_000
MATCH_TICKS = 20
MAX_GAP_S = 2.0


def load_witness(path):
    raw = path.read_bytes()
    index = defaultdict(list)
    for ticks, payload, _ in beast_frames(raw):
        if len(payload) == 28 and int(payload[:2], 16) >> 3 == 17:
            index[payload].append(ticks)
    for times in index.values():
        times.sort()
    return index, {"file": path.name, "sha256": hashlib.sha256(raw).hexdigest()}


def has_witness(index, payload, tick):
    times = index.get(payload, ())
    first = bisect_left(times, tick - MATCH_TICKS)
    return first < len(times) and times[first] <= tick + MATCH_TICKS


def track_knots(fixes, start, stop):
    fixes = sorted(fixes.items())
    times = [t for t, _ in fixes]
    left = bisect_left(times, start)
    if left == len(times) or (times[left] != start and left == 0):
        raise ValueError("no position at or before the start")
    if times[left] != start:
        left -= 1
    right = bisect_left(times, stop)
    if right == len(times):
        raise ValueError("no position at or after the end")
    selected = fixes[left:right+1]
    for (t0, first), (t1, second) in zip(selected, selected[1:]):
        elapsed = t1 - t0
        north = math.radians(second[0]-first[0]) * 6371008.8
        lon_delta = (second[1]-first[1]+180) % 360 - 180
        east = math.radians(lon_delta) * 6371008.8 * math.cos(math.radians((first[0]+second[0])*0.5))
        climb = abs(second[2]-first[2])*0.3048
        if elapsed > MAX_GAP_S or math.hypot(east,north)/elapsed > 430 or climb/elapsed > 60:
            raise ValueError(f"unsupported track step at {t0:g}–{t1:g} s")
    return [[t,*fix[:3]] for t, fix in selected], [fix[3] for _, fix in selected]


def export(args):
    start, stop = args.window
    if not all(map(math.isfinite, args.window)) or not 0 <= start < stop:
        raise ValueError("supply a positive capture-relative window")
    addresses = [address.upper() for address in args.aircraft]
    if len(set(addresses)) != len(addresses):
        raise ValueError("duplicate aircraft")
    witnesses, sources = zip(*(load_witness(path) for path in (args.rx1,args.rx2)))
    fixes = {address: {} for address in addresses}
    velocity = {address: [] for address in addresses}
    raw = args.decoded.read_bytes()
    for line in raw.splitlines():
        row = json.loads(line)
        address = row.get("icao")
        if row.get("df") != 17 or row.get("st") != "ok" or address not in fixes:
            continue
        time = row["t"]
        if not start-MAX_GAP_S <= time <= stop+MAX_GAP_S:
            continue
        tick = round(time*BEAST_RATE)
        mask = sum(int(has_witness(index, row["hex"], tick)) << k for k,index in enumerate(witnesses))
        if mask == 0:
            continue
        pos = row.get("pos")
        code = row.get("tc", 0)
        altitude = row.get("alt")
        if (pos and pos[2] == "global" and 9 <= code <= 18 and altitude is not None
                and abs(pos[0]) <= 90 and abs(pos[1]) <= 180 and -1000 < altitude < 51000):
            fix = [*pos[:2],altitude,mask]
            if time in fixes[address] and fixes[address][time][:3] != fix[:3]:
                raise ValueError(f"{address}: conflicting fixes at {time:g} s")
            fixes[address][time] = fix
        if code == 19 and row.get("sub") in (1,2) and all(k in row for k in ("gs","trk","vr")):
            velocity[address].append([time,row["gs"],row["trk"],row["vr"]])

    tracks = []
    for address in addresses:
        try:
            knots, position_witness = track_knots(fixes[address], start, stop)
        except ValueError as error:
            raise ValueError(f"{address}: {error}") from error
        tracks.append({"source_icao": address, "position": knots, "position_witness": position_witness,
                       "velocity": sorted(velocity[address])})
    return {
        "version": 1,
        "capture": args.capture,
        "window_s": [start,stop],
        "origin_lla": args.origin,
        "position_columns": ["capture_s","latitude_deg","longitude_deg","barometric_altitude_ft"],
        "velocity_columns": ["capture_s","ground_speed_kt","ground_track_deg","vertical_rate_fpm"],
        "witness_bits": {"rx1": 1, "rx2": 2},
        "source": {"decoded_sha256": hashlib.sha256(raw).hexdigest(), "beast": sources,
                   "match_tolerance_ticks": MATCH_TICKS},
        "tracks": tracks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path, help="adsb-decode JSONL from the time-aligned clean union")
    parser.add_argument("--rx1", type=Path, required=True)
    parser.add_argument("--rx2", type=Path, required=True)
    parser.add_argument("--capture", required=True, help="recording or source-window label")
    parser.add_argument("--window", nargs=2, type=float, required=True, metavar=("START","STOP"))
    parser.add_argument("--origin", nargs=3, type=float, required=True, metavar=("LAT","LON","ALT_M"))
    parser.add_argument("--aircraft", action="append", required=True, metavar="ICAO")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        scene = export(args)
        text = json.dumps(scene,indent=2,allow_nan=False)
        with args.out.open("x", encoding="utf-8") as output:
            output.write(text+"\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"exportCorridorScene: {error}\n")
    print(f"Wrote {len(scene['tracks'])} supported tracks to {args.out}")


if __name__ == "__main__":
    main()

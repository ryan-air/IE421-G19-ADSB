#!/usr/bin/env python3
"""Position-by-position comparison of the new decoder with readsb.

    compare_positions.py DIR

DIR holds (see compare-positions.sh, which makes them):
    t.adsbrec    the recording both decoders received
    new.bin      adsb-replay --out of it (TrackUpdate stream)
    sbs.csv      readsb's SBS output, one line per message, "t_ns,line"
    feed.json    feeder.py's timing (maps readsb's wall clock to recording time)

Every position the new decoder emits is matched to a readsb position of the
same aircraft with the same coordinates (SBS prints 5-6 decimals, so within
2e-5 degrees, about 2 m), and the rest on both sides are explained:
    ours only     - a surface position before readsb's first position of that
                    aircraft (readsb decodes surface frames only against the
                    aircraft's own position, ours also against the receiver);
                  - within 2 m of a readsb position that another of ours took;
                  - the rest by message type (surface SBS MSG,2, airborne MSG,3)
    readsb only   in order of the first rule that applies:
                  - next to a corrupted frame of that aircraft (readsb repairs
                    single-bit errors by default; the new decoder rejects them);
                  - a corrupted frame of that aircraft in the 10 s before (its
                    repair gave readsb the other half of an even/odd CPR pair);
                  - the same position printed more often (readsb prints every
                    decoded position, the track engine only changes: one of
                    ours within the last 2 s, or our latest);
                  - our track expired (no frames for 60 s) since readsb's
                    previous position of that aircraft: readsb decodes a lone
                    frame against that position for up to 10 minutes;
                  - readsb paired an even/odd frame more than 10 s / 25 s apart
                    (readsb: airborne up to 30 s depending on speed, surface up
                    to 50 s below 25 kt; ours: 10 s / 25 s);
                  - readsb decoded against the track's last position more than
                    60 s old (readsb keeps it 10 minutes; ours 60 s);
                  - before the new decoder's first position of that aircraft
                    (a track's first fix);
                  - unexplained
Prints a summary, or JSON with --json.
"""

import argparse
import collections
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import load_new_updates  # noqa: E402

MATCH_DEG = 2e-5        # SBS rounding
CORRUPT_WINDOW_NS = 300_000_000  # readsb's output can trail the frame by its 50 ms buffering and more
CPR_PAIR_NS = 10_000_000_000     # even/odd frames pair within 10 s
SURFACE_PAIR_NS = 25_000_000_000
LOCAL_MAX_AGE_NS = 60_000_000_000  # ours decodes against a track position up to 60 s old
FRAME_LAG_NS = 1_000_000_000       # readsb's output time minus the frame's (buffering, probe)
REPEAT_NS = 2_000_000_000          # a readsb position equal to one of ours this recent is a repeat


def crc24_syndrome(frame):
    c = 0
    for x in frame[:-3]:
        c ^= x << 16
        for _ in range(8):
            c = ((c << 1) ^ 0x1FFF409) if c & 0x800000 else (c << 1)
    return (c & 0xFFFFFF) ^ int.from_bytes(frame[-3:], "big")


def load_records(path):
    """{(icao hex, rx_ns): payload} for 112-bit frames, [(rx_ns, icao int)] of corrupted
    ones, and {icao hex: [(rx_ns, surface, odd)]} of clean DF17/18 position frames."""
    data = Path(path).read_bytes()
    if data[:8] != b"ADSBREC1":
        sys.exit(f"{path}: not an .adsbrec file")
    version = struct.unpack_from("<H", data, 8)[0]
    if version not in (1, 2):
        sys.exit(f"{path}: unsupported format version {version}")
    fixed = 20 if version == 1 else 21  # version 2 adds a flags byte at @20
    end = len(data) - 24 if data[-24:-16] == b"ADSBEND1" else len(data)
    recs, corrupt, cpr = {}, [], collections.defaultdict(list)
    pos = 64
    while pos + fixed <= end:
        rx, _rts, _line, _typ, _sig, ln = struct.unpack_from("<QQBBBB", data, pos)
        p = data[pos + fixed:pos + fixed + ln]
        pos += fixed + ln
        if ln != 14:
            continue
        icao = int.from_bytes(p[1:4], "big")
        recs.setdefault((f"{icao:06X}", rx), p)
        if p[0] >> 3 in (17, 18) and crc24_syndrome(p) != 0:  # DF20/21 carry address/parity
            corrupt.append((rx, icao))
        elif p[0] >> 3 in (17, 18) and (5 <= p[4] >> 3 <= 18):
            cpr[f"{icao:06X}"].append((rx, p[4] >> 3 <= 8, (p[6] >> 2) & 1))  # (time, surface, odd)
    return recs, corrupt, cpr


def load_sbs_positions(path, meta):
    """{hex: [(recording-time ns, lat, lon, msg type)]} for SBS MSG,2 and MSG,3 lines with a position."""
    out = collections.defaultdict(list)
    with open(path) as f:
        next(f, None)
        for line in f:
            t_s, _, msg = line.rstrip("\n").partition(",")
            p = msg.split(",")
            if len(p) < 18 or p[0] != "MSG" or p[1] not in ("2", "3") or not p[14] or not p[15]:
                continue
            t = meta["first_rx_ns"] + int((int(t_s) - meta["t0_wall_ns"]) * meta.get("speed", 1.0))
            # readsb marks non-ICAO addresses (TIS-B, anonymous DF18) with '~'; the feed has no such flag
            out[p[4].strip().upper().lstrip("~")].append((t, float(p[14]), float(p[15]), p[1]))
    return out


def load_deletes(path):
    """{icao hex: [event_ts_ns]} of TrackDelete messages in an adsb-replay --out stream."""
    data = Path(path).read_bytes()
    out, off = collections.defaultdict(list), 0
    while off + 2 <= len(data):
        (ln,) = struct.unpack_from("<H", data, off)
        if ln == 16 and data[off + 2] == ord("D"):
            icao, ts = struct.unpack_from("<IQ", data, off + 2 + 4)
            out[f"{icao:06X}"].append(ts)
        off += 2 + ln
    return out


def metres(la1, lo1, la2, lo2):
    return math.hypot((la1 - la2) * 111_195, (lo1 - lo2) * 111_195 * math.cos(math.radians(la1)))


def compare(d, window=None):
    d = Path(d)
    meta = json.loads((d / "feed.json").read_text())
    new, _ = load_new_updates(d / "new.bin")
    recs, corrupt, cpr = load_records(d / "t.adsbrec")
    sbs = load_sbs_positions(d / "sbs.csv", meta)
    deletes = load_deletes(d / "new.bin")
    sbs_all = sbs
    if window:
        # Only positions whose time (seconds into the recording) is in [from, to):
        # leaves out a stretch where the host stalled the feed (see feed.json
        # max_lateness_ms), and the edges of it on both sides.
        lo, hi = (meta["first_rx_ns"] + int(x * 1e9) for x in window)
        new = [r for r in new if lo <= r[0] < hi]
        sbs = {h: [q for q in v if lo <= q[0] < hi] for h, v in sbs.items()}

    ours = collections.defaultdict(list)
    for t, hx, la, lo, _alt in new:
        ours[hx].append((t, la, lo))

    ours_only, theirs_only = [], []
    for hx in set(ours) | set(sbs):
        pool = list(sbs.get(hx, []))
        for t, la, lo in ours.get(hx, []):
            k = next((i for i, q in enumerate(pool) if abs(q[1] - la) < MATCH_DEG and abs(q[2] - lo) < MATCH_DEG), None)
            if k is None:
                ours_only.append((hx, t, la, lo))
            else:
                pool.pop(k)
        theirs_only += [(hx, *q) for q in pool]

    result = {
        "window_s": list(window) if window else None,
        "feed_max_lateness_ms": meta.get("max_lateness_ms"),
        "ours": len(new),
        "readsb_msg3": sum(1 for v in sbs.values() for q in v if q[3] == "3"),
        "readsb_msg2": sum(1 for v in sbs.values() for q in v if q[3] == "2"),
        "matched": len(new) - len(ours_only),
        "corrupted_frames": len(corrupt),
    }

    kinds = collections.Counter()
    for hx, t, la, lo in ours_only:
        p = recs.get((hx, t))
        tc = p[4] >> 3 if p is not None else None
        theirs = sbs.get(hx, [])
        if not any(q[0] <= t + FRAME_LAG_NS for q in theirs) and tc is not None and 5 <= tc <= 8:
            # readsb decodes surface frames only against the aircraft's own
            # position (doLocalCPR); ours also against the receiver (PR #35)
            kinds["surface, before readsb's first position (ours decodes against the receiver)"] += 1
        elif any(metres(la, lo, q[1], q[2]) < 2.0 and abs(q[0] - t) < FRAME_LAG_NS for q in theirs):
            kinds["within 2 m of a readsb position already matched to another of ours"] += 1
        else:
            kinds["surface (TC 5-8)" if tc is not None and 5 <= tc <= 8 else
                  "airborne" if tc is not None and 9 <= tc <= 22 else "no frame found"] += 1
    result["ours_only"] = {"total": len(ours_only), **kinds}

    near = collections.defaultdict(list)
    for rx, icao in corrupt:
        near[icao >> 12].append((rx, icao))  # coarse bucket; one-bit-off addresses checked below

    def corrupt_of(hx):
        h = int(hx, 16)
        cands = [c for b in {h >> 12, *[(h ^ (1 << i)) >> 12 for i in range(24)]} for c in near.get(b, [])]
        return [rx for rx, ic in cands if bin(ic ^ h).count("1") <= 1]

    def long_pair(hx, t):
        """A position frame just before t whose newest partner is beyond our window but none within it."""
        fr = cpr.get(hx, [])
        for i in range(len(fr) - 1, -1, -1):
            rx, surf, odd = fr[i]
            if rx > t:
                continue
            if t - rx > FRAME_LAG_NS:
                return False
            partner = next((q for q in reversed(fr[:i]) if q[1] == surf and q[2] != odd), None)
            if partner is None:
                continue
            gap = rx - partner[0]
            if gap > (SURFACE_PAIR_NS if surf else CPR_PAIR_NS):
                return True
        return False

    def expired_since_readsb(hx, t):
        """Our track expired since readsb's previous position of the aircraft, and
        has had no position since: readsb still has a reference, ours does not."""
        prev = [q[0] for q in sbs_all.get(hx, []) if q[0] < t - 1_000_000]
        gone = [x for x in deletes.get(hx, []) if x <= t]
        if not prev or not gone:
            return False
        last_delete = gone[-1]
        first_prev_after = [x for x in prev if x >= last_delete]
        readsb_ref = prev[-1] if not first_prev_after else first_prev_after[0]
        ours_since = any(last_delete < q[0] <= t + 50_000_000 for q in ours.get(hx, []))
        # readsb's chain of positions reaches back past our delete
        chain_back = any(q < last_delete for q in prev)
        return chain_back and not ours_since and readsb_ref <= t

    why = collections.Counter()
    for hx, t, la, lo, _m in theirs_only:
        bad = corrupt_of(hx)
        mine = ours.get(hx, [])
        before = [q for q in mine if q[0] <= t + 50_000_000]
        if any(abs(t - rx) < CORRUPT_WINDOW_NS for rx in bad):
            why["next to a corrupted frame of that aircraft (readsb repaired it)"] += 1
        elif any(0 < t - rx < CPR_PAIR_NS for rx in bad):
            why["a repaired frame completed readsb's CPR pair"] += 1
        elif any(metres(la, lo, q[1], q[2]) < 1.0 for q in before if t - q[0] < REPEAT_NS) or (
                before and metres(la, lo, before[-1][1], before[-1][2]) < 1.0):
            # readsb prints every decoded position; the engine only changes.
            # Duplicated rebroadcasts (two ADS-R stations) give A, B, A.
            why["the same position, printed more often by readsb"] += 1
        elif expired_since_readsb(hx, t):
            why["our track expired (60 s without frames) and has no position yet, readsb kept its "
                "reference (10 min) and decodes lone frames against it"] += 1
        elif long_pair(hx, t):
            why["a frame whose partner is beyond the fixed 10 s / 25 s windows (readsb's speed rule, now ours too)"] += 1
        elif before and t - before[-1][0] > LOCAL_MAX_AGE_NS:
            why["readsb decoded against a track position over 60 s old"] += 1
        elif not before:
            why["before our first position of that aircraft"] += 1
        else:
            why["unexplained"] += 1
    result["readsb_only"] = {"total": len(theirs_only), **why}
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--window", metavar="FROM:TO", help="only seconds FROM to TO of the recording")
    a = ap.parse_args()
    r = compare(a.dir, tuple(float(x) for x in a.window.split(":")) if a.window else None)
    if a.json:
        print(json.dumps(r, indent=2))
        return
    sb = r["readsb_msg3"] + r["readsb_msg2"]
    if r["window_s"]:
        print(f"window                      {r['window_s'][0]:g}-{r['window_s'][1]:g} s of the recording")
    if (r["feed_max_lateness_ms"] or 0) > 100:
        print(f"WARNING: the feeder ran up to {r['feed_max_lateness_ms']:,.0f} ms late (host stall?); "
              "readsb's side is unreliable around it: use --window")
    print(f"new decoder positions      {r['ours']:>8,}")
    print(f"readsb SBS MSG,3 (airborne) {r['readsb_msg3']:>7,}   -> ours / MSG,3 = {r['ours'] / max(1, r['readsb_msg3']):.3f}")
    print(f"readsb SBS MSG,2 (surface)  {r['readsb_msg2']:>7,}   -> ours / (MSG,2 + MSG,3) = {r['ours'] / max(1, sb):.4f}")
    print(f"matched one to one          {r['matched']:>7,}")
    print(f"only ours                   {r['ours_only']['total']:>7,}")
    for k, v in r["ours_only"].items():
        if k != "total":
            print(f"    {k}: {v:,}")
    print(f"only readsb                 {r['readsb_only']['total']:>7,}   (corrupted frames in the recording: {r['corrupted_frames']:,})")
    for k, v in r["readsb_only"].items():
        if k != "total":
            print(f"    {k}: {v:,}")


if __name__ == "__main__":
    main()

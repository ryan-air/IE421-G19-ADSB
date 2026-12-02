#!/usr/bin/env python3
"""Field-by-field comparison of the new decoder with readsb's SBS output.

    compare_fields.py DIR DECODE.jsonl [--json] [--show N]

DIR is a compare-positions.sh output directory (sbs.csv, feed.json);
DECODE.jsonl is `adsb-decode t.adsbrec --fix` of the same recording (one
line per frame).

readsb fills each SBS line from the message it just decoded, not from its
track (net_io.c modesSendSBSOutput: mm->baro_alt, mm->gs, ...), so this is a
decoder comparison. Every value readsb printed (callsign, altitude, ground
speed, track, vertical rate, squawk) is compared with one frame: each SBS
line is matched to a single frame of the same aircraft received in the second
before readsb's output (readsb buffers its output up to 50 ms, and the probe
adds its own delay), and no frame is matched twice. Lines are taken in time
order (readsb prints them in the order it decoded the frames); a line takes
the earliest unmatched frame there that agrees on every field it printed,
else the earliest unmatched frame carrying the most of its fields. Each value
is then:
    agree        that frame decoded the same value (ground speed and track:
                 readsb prints %.0f; we print ours the same way, and model
                 readsb's airborne speed formula, see frame_values)
    rounding     only a value 1 away (a .5 rounded the other way)
    differ       that frame decodes the field, but to another value
    no frame     no unmatched frame of that aircraft there decodes the field
Positions are compared by compare_positions.py.
"""

import argparse
import collections
import json
import math
import sys
from pathlib import Path

WINDOW_BEFORE_NS = 1_000_000_000
WINDOW_AFTER_NS = 50_000_000

FIELDS = ("callsign", "altitude", "ground speed", "track", "vertical rate", "squawk")


def readsb_movement(m):
    """readsb's surface speeds for movement code m (v0 and v2 forms)."""
    if m >= 125 or m < 2:
        return (0.0,)
    if m == 124:
        return (180.0,)
    for lo, base, step in ((109, 100, 5), (94, 70, 2), (39, 15, 1), (13, 2, 0.5), (9, 1, 0.25)):
        if m >= lo:
            return (base + (m - lo + 0.5) * step,)
    v0 = 0.125 + (m - 2 + 0.5) * 0.125
    v2 = 0.125 + (m - 3 + 0.5) * 0.875 / 6 if m >= 3 else 0.125 / 2
    return (v0, v2)


def repaired_hex(frame, bit):
    """The frame with bit `bit` (0 = first bit) flipped, as adsb-decode --fix repaired it."""
    n = len(frame) * 4
    return format(int(frame, 16) ^ (1 << (n - 1 - bit)), f"0{len(frame)}X")


def frame_values(d):
    """{field: value} a decoded frame carries, in SBS terms."""
    v = {}
    if d.get("st") not in ("ok", "address-parity", "fixed"):
        return v
    if "cs" in d:
        v["callsign"] = d["cs"].strip()
    cb = d.get("commb")
    if isinstance(cb, dict) and "cs" in cb:
        v["callsign"] = cb["cs"].strip()
    if "alt" in d:
        # SBS prints barometric altitude; a GNSS height only converted with
        # readsb's geometric delta, which this lookup does not model.
        v["altitude" if not d.get("gnss") else "gnss altitude"] = d["alt"]
    tc = d.get("tc")
    if "gs" in d and tc is not None and 5 <= tc <= 8:
        # Surface movement codes stand for speed intervals: ours is the lower
        # bound (as pyModeS), readsb's the midpoint (decodeMovementFieldV0/V2;
        # the two differ only for codes 2-8, and readsb picks by ADS-B version).
        # With --fix the movement code comes from the repaired frame.
        frame = repaired_hex(d["hex"], d["fixed_bit"]) if "fixed_bit" in d else d["hex"]
        m = (int(frame[8:22], 16) >> 44) & 0x7F
        v["ground speed"] = readsb_movement(m)
    elif "gs" in d:
        # readsb (mode_s.c, airborne velocity): sqrtf(ns^2 + ew^2 + 0.5), the
        # 0.5 inside the root; ours is sqrt(ns^2 + ew^2). Compare its form.
        v["ground speed"] = math.sqrt(d["gs"] ** 2 + 0.5) if d.get("tc") == 19 else d["gs"]
    if "trk" in d:
        v["track"] = d["trk"]
    elif tc == 19 and d.get("sub") in (1, 2) and d.get("gs") == 0:
        # Both components 0: readsb's speed is sqrtf(0.5) > 0, so it prints
        # the track atan2f(0, 0) = 0; ours has no track at zero speed.
        v["track"] = 0.0
    if "vr" in d:
        v["vertical rate"] = d["vr"]
    if "sq" in d:
        v["squawk"] = d["sq"]
    return v


def load_frames(path):
    """{hex: [(rx_ns, {field: value})]} sorted by time."""
    out = collections.defaultdict(list)
    with open(path) as f:
        for line in f:
            d = json.loads(line)
            v = frame_values(d)
            if v and "icao" in d:
                out[d["icao"].upper()].append((round(d["t"] * 1e9), v))
    for v in out.values():
        v.sort(key=lambda x: x[0])
    return out


def load_sbs(path, meta):
    """[(hex, recording ns, msg type, {field: printed value})]."""
    rows = []
    with open(path) as f:
        next(f, None)
        for line in f:
            t_s, _, msg = line.rstrip("\n").partition(",")
            p = msg.split(",")
            if len(p) < 18 or p[0] != "MSG":
                continue
            t = meta["first_rx_ns"] + int((int(t_s) - meta["t0_wall_ns"]) * meta.get("speed", 1.0))
            v = {}
            if p[10].strip():
                v["callsign"] = p[10].strip()
            if p[11].strip():
                v["altitude"] = p[11].strip()
            if p[12].strip():
                v["ground speed"] = p[12].strip()
            if p[13].strip():
                v["track"] = p[13].strip()
            if p[16].strip():
                v["vertical rate"] = p[16].strip()
            if p[17].strip():
                v["squawk"] = p[17].strip()
            if v:
                rows.append((p[4].strip().upper().lstrip("~"), t, p[1], v))
    return rows


def sbs_form(field, x):
    """A decoded value as readsb's SBS line prints it."""
    if field in ("ground speed", "track"):
        return "%.0f" % x  # as readsb's printf
    return str(x)


def forms_of(field, value):
    """The printed forms of one frame's value (a surface speed can have two)."""
    return {sbs_form(field, x) for x in (value if isinstance(value, tuple) else (value,))}


def close(field, ours, theirs):
    if field in ("ground speed", "track", "altitude", "vertical rate"):
        try:
            return abs(float(ours) - float(theirs)) <= 1 or (field == "track" and abs(abs(float(ours) - float(theirs)) - 360) <= 1)
        except ValueError:
            return False
    return False


def compare(d, decode_path, show=0, window=None):
    d = Path(d)
    meta = json.loads((d / "feed.json").read_text())
    frames = load_frames(decode_path)
    times = {h: [t for t, _ in v] for h, v in frames.items()}
    rows = load_sbs(d / "sbs.csv", meta)
    if window:
        lo, hi = (meta["first_rx_ns"] + int(x * 1e9) for x in window)
        rows = [r for r in rows if lo <= r[1] < hi]

    import bisect
    res = {f: collections.Counter() for f in FIELDS}
    examples = collections.defaultdict(list)
    used = collections.defaultdict(set)  # hex -> indices of frames already matched
    for hx, t, mtype, vals in sorted(rows, key=lambda r: r[1]):
        fr = frames.get(hx, [])
        ts = times.get(hx, [])
        lo = bisect.bisect_left(ts, t - WINDOW_BEFORE_NS)
        hi = bisect.bisect_right(ts, t + WINDOW_AFTER_NS)
        free = [i for i in range(lo, hi) if i not in used[hx]]
        best, best_key = None, None
        for i in free:
            v = fr[i][1]
            carried = [f for f in vals if f in v]
            agreeing = sum(vals[f] in forms_of(f, v[f]) for f in carried)
            key = (agreeing == len(vals), len(carried), agreeing)
            if carried and (best_key is None or key > best_key):  # earliest wins a tie
                best, best_key = i, key
        if best is not None:
            used[hx].add(best)
        v = fr[best][1] if best is not None else {}
        for f, theirs in vals.items():
            forms = forms_of(f, v[f]) if f in v else set()
            if theirs in forms:
                k = "agree"
            elif any(close(f, x, theirs) for x in forms):
                k = "rounding"
            elif forms:
                k = "differ"
            else:
                k = "no frame"
            res[f][k] += 1
            if k in ("differ", "no frame", "rounding") and len(examples[(f, k)]) < show:
                examples[(f, k)].append({"hex": hx, "t": (t - meta["first_rx_ns"]) / 1e9, "msg": mtype,
                                         "readsb": theirs, "ours": sorted(forms)[:6]})
    out = {f: dict(c) | {"total": sum(c.values())} for f, c in res.items()}
    if show:
        out["examples"] = {f"{f}: {k}": v for (f, k), v in examples.items()}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("decode")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--show", type=int, default=0, help="print up to N examples per disagreement kind")
    ap.add_argument("--window", metavar="FROM:TO", help="only seconds FROM to TO of the recording")
    a = ap.parse_args()
    r = compare(a.dir, a.decode, a.show, tuple(float(x) for x in a.window.split(":")) if a.window else None)
    if a.json:
        print(json.dumps(r, indent=2))
        return
    print(f"{'field':15}{'readsb values':>14}{'agree':>10}{'share':>9}{'rounding':>10}{'differ':>8}{'no frame':>10}")
    for f in FIELDS:
        c = r[f]
        n = c["total"]
        print(f"{f:15}{n:>14,}{c.get('agree', 0):>10,}{c.get('agree', 0) / max(1, n):>9.4%}"
              f"{c.get('rounding', 0):>10,}{c.get('differ', 0):>8,}{c.get('no frame', 0):>10,}")
    for k, v in r.get("examples", {}).items():
        print(f"\n{k}")
        for e in v:
            print("   ", e)


if __name__ == "__main__":
    sys.exit(main())

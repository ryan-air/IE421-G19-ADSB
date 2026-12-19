#!/usr/bin/env python3
"""Per-receiver x decoding-method comparison for simultaneous recordings.

Several receivers record the same sky at the same time; each recording is
decoded by several methods (adsb-demod settings, adsb-sic, readsb, ...).
This script answers, per receiver and method: how many frames came out, how
many of them another receiver heard too, and what the rest look like.

Steps:

1. Clock map. Every output is mapped onto the reference output's clock with
   a straight line (offset + ppm), fitted from DF17 payloads that occur
   exactly once in both outputs. Points more than --fit-gate-ms from the
   median offset are left out.
2. Dedupe. Within one output the same payload again within --tol-us is
   dropped.
3. Pools. Per receiver, the union of every method's frames.
4. Confirmed. A frame is confirmed when the same payload is in another
   receiver's pool within --tol-us.
5. Oracle. From frames (of --oracle-methods) confirmed by at least one other
   receiver: the set of addresses, their altitudes and their Mode A codes.
6. Frames heard alone are classified:
   - DF11/17/18 (CRC-checked address): address known to the oracle, else a
     new address with at least --rare-frames frames in that output, or fewer;
   - address-parity replies (DF0/4/16/20 altitude, DF5/21 identity): agrees
     with the oracle's nearest value for that address (altitude within
     --alt-tol-ft in --alt-window-s, identity equal in --id-window-s),
     disagrees, or no reference.

'Alone' does not mean false: the other receivers may simply not have heard
the frame (antenna pattern, gain). The control check prints how often
*confirmed* replies disagree with the oracle, which bounds how often a real
reply disagrees by chance.

Inputs are RX:METHOD:FILE. FILE is a Beast stream (12 MHz timestamps), or,
if it ends in .txt, lines of 'SECONDS HEX'. Pure Python standard library.
"""

import argparse
import bisect
import collections
import json
from pathlib import Path
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "scripts"))
from beast_frames import beast_frames  # noqa: E402

TICK_HZ = 12e6

# --- Mode S helpers -----------------------------------------------------------
CRC_POLY = 0xFFF409


def _crc_table():
    table = []
    for byte in range(256):
        c = byte << 16
        for _ in range(8):
            c = ((c << 1) ^ CRC_POLY) & 0xFFFFFF if c & 0x800000 else (c << 1) & 0xFFFFFF
        table.append(c)
    return table


_CRC_TABLE = _crc_table()


def crc24(data):
    """Mode S CRC-24 of the bytes (remainder, no parity appended)."""
    c = 0
    for x in data:
        c = ((c << 8) & 0xFFFFFF) ^ _CRC_TABLE[((c >> 16) ^ x) & 0xFF]
    return c


def syndrome(payload_hex):
    """CRC of the data bits XOR the parity field: 0 for a clean DF11/17/18."""
    b = bytes.fromhex(payload_hex)
    return crc24(b[:-3]) ^ int.from_bytes(b[-3:], "big")


def downlink_format(payload_hex):
    return int(payload_hex[:2], 16) >> 3


def address(payload_hex):
    """ICAO address: AA field for DF11/17/18, else parity XOR CRC (address parity)."""
    if downlink_format(payload_hex) in (11, 17, 18):
        return int(payload_hex[2:8], 16)
    return syndrome(payload_hex)


def ac13_ft(payload_hex):
    """Altitude of a DF0/4/16/20 reply (25 ft encoding only), or None."""
    v = int(payload_hex, 16) >> (len(payload_hex) * 4 - 32) & 0x1FFF   # bits 20..32
    if v == 0 or v & 0x40:          # no altitude, or metric (M bit)
        return None
    if not v & 0x10:                # Q = 0: Gillham, not decoded here
        return None
    n = ((v & 0x1F80) >> 2) | ((v & 0x20) >> 1) | (v & 0xF)
    return n * 25 - 1000


def df17_alt_ft(payload_hex):
    """Barometric altitude of a DF17/18 airborne position (TC 9-18, 25 ft), or None."""
    me = int(payload_hex[8:22], 16)
    tc = me >> 51
    if not 9 <= tc <= 18:
        return None
    v = me >> 36 & 0xFFF
    if v == 0 or not v & 0x10:
        return None
    n = ((v & 0xFE0) >> 1) | (v & 0xF)
    return n * 25 - 1000


def id13(payload_hex):
    """Raw 13-bit identity (Mode A code) field of a DF5/21 reply."""
    return int(payload_hex, 16) >> (len(payload_hex) * 4 - 32) & 0x1FFF


ALT_DF = (0, 4, 16, 20)
ID_DF = (5, 21)
CRC_DF = (11, 17, 18)


def reply_altitude(payload_hex):
    df = downlink_format(payload_hex)
    if df in (17, 18):
        return df17_alt_ft(payload_hex)
    if df in ALT_DF:
        return ac13_ft(payload_hex)
    return None


# --- loading ------------------------------------------------------------------
def load_rows(path):
    """(seconds, HEX) for Mode S frames, sorted. Beast, or 'SECONDS HEX' text for .txt."""
    path = Path(path)
    if path.suffix == ".txt":
        rows = []
        with path.open() as f:
            for n, line in enumerate(f, 1):
                parts = line.split()
                if not parts:
                    continue
                if len(parts) != 2:
                    raise ValueError(f"{path}:{n}: expected 'SECONDS HEX'")
                rows.append((float(parts[0]), parts[1].upper()))
    else:
        rows = []
        for ticks, payload, _ in beast_frames(path.read_bytes()):
            # A timestamp just below 2^48 is a small negative one (readsb at startup).
            ticks = ticks if ticks < 1 << 47 else ticks - (1 << 48)
            rows.append((ticks / TICK_HZ, payload))
    rows = [(t, h) for t, h in rows if len(h) in (14, 28)]   # Mode S only
    rows.sort()
    return rows


def unique_df17(rows):
    """{payload: time} for DF17 payloads (CA 4/5: 8C/8D) that occur exactly once."""
    counts = collections.Counter(h for _, h in rows if h[:2] in ("8D", "8C"))
    return {h: t for t, h in rows if counts.get(h) == 1}


def fit_clock(ref_rows, rows, gate_s=1e-3):
    """Fit rows_time = ref_time + a + b * ref_time from unique DF17 payloads.

    Returns (a seconds, b, residual sd seconds, points used)."""
    a_, b_ = unique_df17(ref_rows), unique_df17(rows)
    pts = sorted((a_[h], b_[h] - a_[h]) for h in a_.keys() & b_.keys())
    if not pts:
        raise ValueError("no unique DF17 payload in common with the reference")
    med = statistics.median(y for _, y in pts)
    good = [(x, y) for x, y in pts if abs(y - med) < gate_s]
    n = len(good)
    mx = sum(x for x, _ in good) / n
    my = sum(y for _, y in good) / n
    sxx = sum((x - mx) ** 2 for x, _ in good)
    b = sum((x - mx) * (y - my) for x, y in good) / sxx if sxx > 0 else 0.0
    a = my - b * mx
    res = [y - a - b * x for x, y in good]
    return a, b, statistics.pstdev(res), n


def dedupe(rows, tol):
    """Drop a payload repeated within tol of its last kept copy (rows sorted by time)."""
    out, last = [], {}
    for t, h in rows:
        if h in last and t - last[h] < tol:
            continue
        last[h] = t
        out.append((t, h))
    return out


def build_index(row_lists):
    idx = collections.defaultdict(list)
    for rows in row_lists:
        for t, h in rows:
            idx[h].append(t)
    for v in idx.values():
        v.sort()
    return idx


def seen(idx, h, t, tol):
    v = idx.get(h)
    if not v:
        return False
    i = bisect.bisect_left(v, t - tol)
    return i < len(v) and v[i] <= t + tol


def nearest(lst, t, win, exclude=None):
    """Closest (time, value) to t within win; with exclude, entries within it of t are skipped."""
    if not lst:
        return None
    i = bisect.bisect_left(lst, (t,))
    best = None
    for step, start in ((-1, i - 1), (1, i)):
        j = start
        while 0 <= j < len(lst):
            d = abs(lst[j][0] - t)
            if d > win:
                break
            if exclude is None or d > exclude:
                if best is None or d < abs(best[0] - t):
                    best = lst[j]
                break
            j += step
    return best


# --- analysis -----------------------------------------------------------------
COLUMNS = ("frames", "confirmed", "aircraft", "crc_known", "crc_new_frequent", "crc_new_rare",
           "ap_agrees", "ap_disagrees", "ap_no_reference")


class Params:
    def __init__(self, tol_s=50e-6, fit_gate_s=1e-3, alt_window_s=30.0, id_window_s=60.0,
                 alt_tol_ft=500, rare_frames=5, oracle_methods=None, control_method=None):
        self.tol_s = tol_s
        self.fit_gate_s = fit_gate_s
        self.alt_window_s = alt_window_s
        self.id_window_s = id_window_s
        self.alt_tol_ft = alt_tol_ft
        self.rare_frames = rare_frames
        self.oracle_methods = oracle_methods
        self.control_method = control_method


def classify_reply(h, t, ic, oracle, p):
    """'ap_agrees' / 'ap_disagrees' / 'ap_no_reference' for an address-parity reply."""
    df = downlink_format(h)
    if df in ALT_DF:
        alt = ac13_ft(h)
        ref = nearest(oracle["alt"].get(ic, []), t, p.alt_window_s)
        if alt is None or ref is None:
            return "ap_no_reference"
        return "ap_agrees" if abs(alt - ref[1]) <= p.alt_tol_ft else "ap_disagrees"
    if df in ID_DF:
        ref = nearest(oracle["id"].get(ic, []), t, p.id_window_s)
        if ref is None:
            return "ap_no_reference"
        return "ap_agrees" if ref[1] == id13(h) else "ap_disagrees"
    return "ap_no_reference"


def analyse(raw, ref_key, p):
    """raw: {(rx, method): rows}. Returns a result dict (clock, counts, control)."""
    if ref_key not in raw:
        raise ValueError(f"reference {ref_key[0]}:{ref_key[1]} is not among the inputs")
    receivers = list(dict.fromkeys(rx for rx, _ in raw))
    if len(receivers) < 2:
        raise ValueError("need at least two receivers")
    methods = list(dict.fromkeys(m for _, m in raw))
    oracle_methods = p.oracle_methods or methods
    control_method = p.control_method or ref_key[1]

    clock, data = {}, {}
    ref_rows = raw[ref_key]
    for key, rows in raw.items():
        if key == ref_key:
            a = b = sd = 0.0
            n = 0
        else:
            a, b, sd, n = fit_clock(ref_rows, rows, p.fit_gate_s)
        clock[key] = (a, b, sd, n)
        # other = ref + a + b*ref  ->  ref = (other - a) / (1 + b)
        data[key] = dedupe(sorted(((t - a) / (1 + b), h) for t, h in rows), p.tol_s)

    pool = {rx: build_index(rows for (r, _), rows in data.items() if r == rx) for rx in receivers}

    def confirmed(rx, h, t):
        return any(seen(pool[o], h, t, p.tol_s) for o in receivers if o != rx)

    # Oracle from confirmed frames only.
    alt_ref = collections.defaultdict(list)
    id_ref = collections.defaultdict(list)
    icaos = set()
    for rx in receivers:
        for m in oracle_methods:
            for t, h in data.get((rx, m), ()):
                if not confirmed(rx, h, t):
                    continue
                ic = address(h)
                icaos.add(ic)
                alt = reply_altitude(h)
                if alt is not None:
                    alt_ref[ic].append((t, alt))
                if downlink_format(h) in ID_DF:
                    id_ref[ic].append((t, id13(h)))
    for d in (alt_ref, id_ref):
        for v in d.values():
            v.sort()
    oracle = {"icao": icaos, "alt": alt_ref, "id": id_ref}

    counts = {}
    for (rx, m), rows in data.items():
        c = dict.fromkeys(COLUMNS, 0)
        seen_icaos = set()
        per_addr = collections.Counter(address(h) for _, h in rows if downlink_format(h) in CRC_DF)
        for t, h in rows:
            c["frames"] += 1
            ic = address(h)
            if confirmed(rx, h, t):
                c["confirmed"] += 1
                seen_icaos.add(ic)
                continue
            if downlink_format(h) in CRC_DF:
                if ic in icaos:
                    c["crc_known"] += 1
                    seen_icaos.add(ic)
                elif per_addr[ic] >= p.rare_frames:
                    c["crc_new_frequent"] += 1
                else:
                    c["crc_new_rare"] += 1
                continue
            c[classify_reply(h, t, ic, oracle, p)] += 1
        c["aircraft"] = len(seen_icaos)
        counts[(rx, m)] = c

    # Control: confirmed altitude replies against the oracle without their own entries.
    control = {}
    for rx in receivers:
        c = collections.Counter()
        for t, h in data.get((rx, control_method), ()):
            if downlink_format(h) not in ALT_DF or not confirmed(rx, h, t):
                continue
            alt = ac13_ft(h)
            ref = nearest(alt_ref.get(address(h), []), t, p.alt_window_s, exclude=1e-4)
            if alt is None or ref is None:
                c["no_reference"] += 1
            elif abs(alt - ref[1]) <= p.alt_tol_ft:
                c["agrees"] += 1
            else:
                c["disagrees"] += 1
        control[rx] = {k: c[k] for k in ("agrees", "disagrees", "no_reference")}

    return {"receivers": receivers, "methods": methods, "reference": list(ref_key),
            "oracle_methods": list(oracle_methods), "control_method": control_method,
            "clock": clock, "counts": counts, "control": control,
            "oracle_addresses": len(icaos)}


# --- output -------------------------------------------------------------------
HEADER = ("| Method | Frames | Confirmed by another receiver | Aircraft (confirmed) "
          "| Alone, CRC-checked, known aircraft | Alone, CRC, new address with >= {r} frames "
          "| Alone, CRC, new address with < {r} frames | Alone, reply agrees with track "
          "| Alone, reply disagrees | Alone, no reference |")


def markdown(res, labels, p):
    out = [f"Reference clock: {res['reference'][0]} ({labels.get(res['reference'][1], res['reference'][1])}). "
           f"Match window {p.tol_s * 1e6:g} us. Oracle from methods: {', '.join(res['oracle_methods'])}.", ""]
    out.append("Clock maps onto the reference:")
    out.append("")
    out.append("| Receiver | Method | Offset (ms) | Rate (ppm) | Residual sd (us) | Unique DF17 used |")
    out.append("|---|---|---:|---:|---:|---:|")
    for (rx, m), (a, b, sd, n) in res["clock"].items():
        if n:
            out.append(f"| {rx} | {m} | {a * 1e3:+.4f} | {b * 1e6:+.2f} | {sd * 1e6:.2f} | {n:,} |")
    for rx in res["receivers"]:
        out += ["", f"### {rx}", "", HEADER.format(r=p.rare_frames), "|---|" + "---:|" * 9]
        for m in res["methods"]:
            c = res["counts"].get((rx, m))
            if c is None:
                continue
            pct = 100 * c["confirmed"] / max(1, c["frames"])
            out.append(f"| {labels.get(m, m)} | {c['frames']:,} | {c['confirmed']:,} ({pct:.1f}%) | {c['aircraft']} | "
                       f"{c['crc_known']:,} | {c['crc_new_frequent']:,} | {c['crc_new_rare']:,} | "
                       f"{c['ap_agrees']:,} | {c['ap_disagrees']:,} | {c['ap_no_reference']:,} |")
    out += ["", f"Control ({labels.get(res['control_method'], res['control_method'])}): confirmed altitude replies "
            "against the oracle, own entries left out:", ""]
    for rx in res["receivers"]:
        out.append("- " + control_line(rx, res["control"][rx]))
    return "\n".join(out) + "\n"


def control_line(rx, c):
    n = c["agrees"] + c["disagrees"]
    return (f"{rx}: agree {c['agrees']:,}, disagree {c['disagrees']:,} "
            f"({100 * c['disagrees'] / max(1, n):.3f}%), no reference {c['no_reference']:,}")


def to_json(res, labels, p):
    return {
        "reference": res["reference"],
        "params": {"tol_us": p.tol_s * 1e6, "fit_gate_ms": p.fit_gate_s * 1e3, "alt_window_s": p.alt_window_s,
                   "id_window_s": p.id_window_s, "alt_tol_ft": p.alt_tol_ft, "rare_frames": p.rare_frames,
                   "oracle_methods": res["oracle_methods"], "control_method": res["control_method"]},
        "labels": labels,
        "oracle_addresses": res["oracle_addresses"],
        "clock": [{"receiver": rx, "method": m, "offset_s": a, "ppm": b * 1e6, "residual_sd_s": sd, "points": n}
                  for (rx, m), (a, b, sd, n) in res["clock"].items()],
        "counts": [{"receiver": rx, "method": m, **c} for (rx, m), c in res["counts"].items()],
        "control": res["control"],
    }


def parse_input(spec):
    parts = spec.split(":", 2)
    if len(parts) != 3 or not all(parts):
        raise argparse.ArgumentTypeError(f"expected RX:METHOD:FILE, got {spec!r}")
    return parts[0], parts[1], parts[2]


def parse_key(spec):
    parts = spec.split(":")
    if len(parts) != 2 or not all(parts):
        raise argparse.ArgumentTypeError(f"expected RX:METHOD, got {spec!r}")
    return tuple(parts)


def parse_label(spec):
    if "=" not in spec:
        raise argparse.ArgumentTypeError(f"expected METHOD=TEXT, got {spec!r}")
    return tuple(spec.split("=", 1))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("inputs", nargs="+", type=parse_input, metavar="RX:METHOD:FILE")
    ap.add_argument("--ref", type=parse_key, required=True, metavar="RX:METHOD", help="reference output (its clock)")
    ap.add_argument("--tol-us", type=float, default=50.0, help="match and dedupe window (default 50)")
    ap.add_argument("--fit-gate-ms", type=float, default=1.0, help="clock fit: drop points this far from the median offset")
    ap.add_argument("--alt-window-s", type=float, default=30.0)
    ap.add_argument("--id-window-s", type=float, default=60.0)
    ap.add_argument("--alt-tol-ft", type=int, default=500)
    ap.add_argument("--rare-frames", type=int, default=5, help="new address with fewer frames counts as rare")
    ap.add_argument("--oracle-methods", help="comma list of methods whose confirmed frames build the oracle (default all)")
    ap.add_argument("--control-method", help="method for the control check (default the reference's)")
    ap.add_argument("--label", action="append", type=parse_label, default=[], metavar="METHOD=TEXT")
    ap.add_argument("--markdown", type=Path, help="write the tables here (default stdout)")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    if args.tol_us <= 0 or args.fit_gate_ms <= 0:
        ap.error("--tol-us and --fit-gate-ms must be positive")

    raw = {}
    for rx, m, f in args.inputs:
        if (rx, m) in raw:
            ap.error(f"{rx}:{m} given twice")
        try:
            raw[(rx, m)] = load_rows(f)
        except OSError as e:
            ap.error(str(e))
    oracle_methods = args.oracle_methods.split(",") if args.oracle_methods else None
    methods = {m for _, m in raw}
    for m in (oracle_methods or []) + ([args.control_method] if args.control_method else []):
        if m not in methods:
            ap.error(f"method {m!r} is not among the inputs")
    p = Params(tol_s=args.tol_us * 1e-6, fit_gate_s=args.fit_gate_ms * 1e-3, alt_window_s=args.alt_window_s,
               id_window_s=args.id_window_s, alt_tol_ft=args.alt_tol_ft, rare_frames=args.rare_frames,
               oracle_methods=oracle_methods, control_method=args.control_method)
    try:
        res = analyse(raw, args.ref, p)
    except ValueError as e:
        print(f"multi_rx_table: {e}", file=sys.stderr)
        return 1
    labels = dict(args.label)
    text = markdown(res, labels, p)
    if args.markdown:
        args.markdown.write_text(text)
    else:
        sys.stdout.write(text)
    if args.json:
        args.json.write_text(json.dumps(to_json(res, labels, p), indent=2) + "\n")
    print("control (confirmed altitude replies vs oracle):", file=sys.stderr)
    for rx in res["receivers"]:
        print("  " + control_line(rx, res["control"][rx]), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

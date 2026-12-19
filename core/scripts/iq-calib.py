#!/usr/bin/env python3
"""Channel statistics of a 1090 MHz IQ recording, to calibrate adsb-iqsynth.

    iq-calib.py INPUT [INPUT ...] [--seconds S] [--offset S] [--jitter N] [--json]

INPUT is a SigMF recording (NAME.sigmf-data or NAME.sigmf-meta: format and
rate from the metadata) or a raw file with its format after '@'
(FILE@sc16q11, FILE@cs16, FILE@cu8, FILE@cs8, FILE@cf32; --rate gives the
rate, default 2.4e6). Several inputs print side by side, so a real capture
and a generated scene can be compared column by column.

Each input is demodulated with adsb-demod --modeac (the first --seconds
after --offset; default 60 s; --demod gives the binary) and measured:

  traffic      Mode S frames per second by downlink format; aircraft =
               distinct DF11/17/18 addresses; per-aircraft rates
  Mode A/C     clean replies, framing pairs and garbled pairs per second
               (adsb-demod's own counts: they depend on the noise floor and
               the gate, so compare recordings of similar gain)
  SNR          per decoded Mode S frame: mean power at its pulse centres
               over the noise power (complex, full bandwidth: the same
               definition as adsb-iqsynth's adsb:snr_db), percentiles
  carrier      per-frame carrier from the pulse-weighted spectrum; per
               aircraft (>= 5 frames) median; the main group (shortest
               half, widened to 2.5 sigma) and its robust sd; aircraft more
               than 30 kHz above or below the group centre
  overlap      share of Mode S frames whose span overlaps another decoded
               frame (Mode S or Mode A/C)
  occupancy    adsb-demod's gated share; share of samples 6, 10 and 20 dB
               over the noise power; share of 5 us blocks whose mean power
               is 3 dB over it (weak energy no decoder resolves; Gaussian
               noise alone gives ~0.0001 and 0.0)
  pulses       (--jitter N, default 100; 0 = off) per-pulse complex
               amplitudes of up to N strong isolated DF17s (SNR >= 28 dB,
               no other decoded frame within 150 us, not clipped; at most 3
               per aircraft, strongest first) by least squares on the known
               pulse positions (merged 1 us pulses as one), after removing
               the frame's carrier and phase. Per frame, corrected for
               noise: amplitude sd; white phase sd (from neighbouring
               pulses); slow phase sd (the rest of the phase variance:
               wander across the reply). Medians per aircraft, then the
               median (and p90) over aircraft. Also the fit residual
               relative to the model: the within-pulse mismatch of an ideal
               rectangular pulse, which no per-pulse gain can remove

Needs numpy. Slow parts: the pulse fit (~0.5 s per frame).
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")  # multithreaded BLAS is far slower on these small solves

import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from beast_frames import beast_frames  # noqa: E402

SIGMF_TYPES = {"cu8": "cu8", "ci8": "cs8", "ci16_le": "cs16", "cf32_le": "cf32"}
DTYPES = {"cu8": (np.uint8, 127.5, 128.0), "cs8": (np.int8, 0.0, 128.0), "cs16": (np.int16, 0.0, 32768.0),
          "sc16q11": (np.int16, 0.0, 2048.0), "cf32": (np.float32, 0.0, 1.0)}
DEMOD_FORMAT = {"cu8": "cu8", "cs8": "cs8", "cs16": "cs16", "sc16q11": "sc16q11", "cf32": "cf32"}
MODE_AC_F2_US = 20.3
MODE_AC_SPAN_US = 25.1


def open_input(spec, rate):
    path, _, fmt = spec.partition("@")
    if path.endswith(".sigmf-meta") or path.endswith(".sigmf-data"):
        base = path.rsplit(".", 1)[0]
        meta = json.load(open(base + ".sigmf-meta"))
        g = meta["global"]
        fmt = fmt or SIGMF_TYPES[g["core:datatype"]]
        rate = float(g["core:sample_rate"])
        path = base + ".sigmf-data"
    if fmt not in DTYPES:
        raise SystemExit(f"iq-calib: {spec}: give the format as FILE@FORMAT ({', '.join(DTYPES)})")
    return path, fmt, rate


class Iq:
    def __init__(self, path, fmt, first, count):
        dtype, self.bias, self.scale = DTYPES[fmt]
        raw = np.memmap(path, dtype=dtype, mode="r")
        total = len(raw) // 2
        self.first = min(first, total)
        self.count = max(0, min(count, total - self.first))
        self.raw = raw

    def get(self, a, b):
        """Samples [a, b) relative to the analysed start, as complex128."""
        a = max(0, a)
        b = min(self.count, b)
        if b <= a:
            return np.zeros(0, complex)
        x = np.asarray(self.raw[2 * (self.first + a):2 * (self.first + b)], dtype=np.float64)
        x = (x - self.bias) / self.scale
        return x[0::2] + 1j * x[1::2]


def run_demod(demod, iq, fmt, rate, workdir, tag):
    beast = os.path.join(workdir, tag + ".beast")
    cmd = [demod, "-", "--format", DEMOD_FORMAT[fmt], "--rate", repr(rate), "--modeac", "--beast", beast]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    step = 1 << 20
    try:
        for a in range(0, iq.count, step):
            b = min(iq.count, a + step)
            proc.stdin.write(np.asarray(iq.raw[2 * (iq.first + a):2 * (iq.first + b)]).tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode()
    if proc.wait() != 0:
        raise SystemExit(f"iq-calib: adsb-demod failed:\n{err}")
    return open(beast, "rb").read(), err


def demod_counts(err):
    out = {}
    for line in err.splitlines():
        words = line.replace(",", " ").replace("(", " ").replace(")", " ").split()
        if "Mode A/C:" in line:
            out["ac_replies"] = int(words[words.index("replies") - 1])
            out["ac_framing_pairs"] = int(words[words.index("framing") - 3])
            out["ac_garbled"] = int(words[words.index("garbled") - 3])
        elif line.strip().startswith("gated") and "preambles" in line:
            out["gated"] = int(words[1])
            out["preambles"] = int(words[words.index("preambles") - 1])
    return out


def half_chips(payload_hex):
    bits = np.unpackbits(np.frombuffer(bytes.fromhex(payload_hex), dtype=np.uint8))
    return np.concatenate([[0, 2, 7, 9], 16 + 2 * np.arange(len(bits)) + (1 - bits)])


def noise_power(iq):
    """Complex noise power: low decile of 64-sample window means of |x|^2,
    scaled to the mean for pure Gaussian noise."""
    w = 64
    means = []
    step = 1 << 22
    for a in range(0, iq.count, step):
        x = iq.get(a, a + step)
        p = (x.real ** 2 + x.imag ** 2)[: len(x) // w * w].reshape(-1, w).mean(axis=1)
        means.append(p[:: 7])
    m = np.concatenate(means)
    return float(np.percentile(m, 10) / (1.0 - 1.2816 / np.sqrt(w)))


def occupancy(iq, npow, rate):
    """Shares of samples 6, 10 and 20 dB over the noise power, and of 5 us
    blocks whose mean power is 3 dB over it (weak, unresolved energy)."""
    over = np.zeros(3)
    blocks = blocks3 = n = 0
    blk = max(1, int(round(5e-6 * rate)))
    step = blk * (1 << 18)
    for a in range(0, iq.count, step):
        x = iq.get(a, a + step)
        p = (x.real ** 2 + x.imag ** 2) / npow
        for i, db in enumerate((6, 10, 20)):
            over[i] += np.count_nonzero(p > 10 ** (db / 10))
        n += len(p)
        m = p[: len(p) // blk * blk].reshape(-1, blk).mean(axis=1)
        blocks += len(m)
        blocks3 += int(np.count_nonzero(m > 10 ** 0.3))
    return over / max(n, 1), blocks3 / max(blocks, 1)


def shorth_group(v):
    """Centre and robust sd of the main group: shortest half, then the
    median of everything within 2.5 sigma of it."""
    v = np.sort(np.asarray(v, float))
    n = len(v)
    if n < 4:
        return float(np.median(v)) if n else float("nan"), float("nan")
    h = (n + 1) // 2
    widths = v[h - 1:] - v[: n - h + 1]
    i = int(np.argmin(widths))
    sigma = max(widths[i] / 1.349, 1.0)
    centre = float(np.median(v[i:i + h]))
    for _ in range(3):
        inside = v[np.abs(v - centre) <= 2.5 * sigma]
        centre = float(np.median(inside))
        sigma = max(1.4826 * float(np.median(np.abs(inside - centre))), 1.0)
    return centre, sigma


# ---- per-pulse fit -------------------------------------------------------

_TABLES = {}


def pulse_table(spu):
    """Box pulse of half a microsecond seen through a 1-sample aperture,
    tabulated against (sample time - pulse start)."""
    if spu not in _TABLES:
        sub = 64
        fine = np.arange(-6 * sub, 8 * sub) / sub
        v = ((fine >= 0) & (fine < spu / 2)).astype(float)
        v = np.convolve(v, np.ones(sub) / sub, mode="same")
        _TABLES[spu] = (fine, v)
    return _TABLES[spu]


def fit_pulses(x, t0, hcs, spu):
    """Complex amplitude per physical pulse; returns (gains, centres_us,
    widths, residual/model power, carrier cycles/sample, noise var factor)."""
    n = len(x)
    tau, h = pulse_table(spu)
    starts = t0 + hcs * spu / 2
    B = np.interp(np.arange(n)[:, None] - starts[None, :], tau, h, left=0.0, right=0.0)
    groups = []
    for j, k in enumerate(hcs):
        if groups and hcs[groups[-1][-1]] == k - 1:
            groups[-1].append(j)
        else:
            groups.append([j])
    M = np.stack([B[:, g].sum(axis=1) for g in groups], axis=1)
    centres = np.array([(t0 + (hcs[g[0]] + 0.5 * len(g)) * spu / 2) for g in groups])
    w = M.sum(axis=1)
    spec = np.fft.fft(x * w, 8192)
    k = int(np.argmax(np.abs(spec)))
    fr = (k if k < 4096 else k - 8192) / 8192
    MtM = M.T @ M
    solve = np.linalg.solve(MtM, M.T)
    for _ in range(3):
        d = x * np.exp(-2j * np.pi * fr * np.arange(n))
        G = solve @ d
        ph = np.unwrap(np.angle(G))
        wts = np.abs(G)
        coef = np.polyfit(centres, ph, 1, w=wts)
        fr += coef[0] / (2 * np.pi)
    d = x * np.exp(-2j * np.pi * fr * np.arange(n))
    G = solve @ d
    res = d - M @ G
    model = M @ G
    nfac = float(np.mean(np.diag(np.linalg.inv(MtM))))
    return G, centres / spu, np.array([len(g) for g in groups]), \
        float(np.sum(np.abs(res) ** 2) / np.sum(np.abs(model) ** 2)), fr, nfac


def pulse_stats(iq, frames, spu, npow, count, min_snr, per_aircraft):
    pos = np.array([f[0] for f in frames])
    span = 150 * spu
    sigma2 = npow / 2  # per component
    cand = []
    for i, (p0, payload, _) in enumerate(frames):
        if len(payload) != 28 or (int(payload[:2], 16) >> 3) != 17:
            continue
        lo = np.searchsorted(pos, p0 - span)
        hi = np.searchsorted(pos, p0 + 120 * spu + span)
        if hi - lo > 1:
            continue
        hcs = half_chips(payload)
        n0 = int(np.floor(p0)) - 3
        x = iq.get(n0, n0 + int(np.ceil(120 * spu)) + 8)
        if len(x) < 100 * spu or max(np.max(np.abs(x.real)), np.max(np.abs(x.imag))) >= 0.98:
            continue  # cut off, or clipped by the ADC
        idx = np.clip(np.round(p0 - n0 + (hcs + 0.5) * spu / 2).astype(int), 0, len(x) - 1)
        snr = 10 * np.log10(np.mean(np.abs(x[idx]) ** 2) / npow)
        if snr >= min_snr:
            cand.append((snr, i, n0))
    # Strongest first, at most per_aircraft frames per address: transponders
    # differ, and the strongest frames often come from two or three aircraft.
    cand.sort(reverse=True)
    taken = {}
    rows = []
    for snr, i, n0 in cand:
        if len(rows) >= count:
            break
        p0, payload, _ = frames[i]
        addr = payload[2:8]
        if taken.get(addr, 0) >= per_aircraft:
            continue
        taken[addr] = taken.get(addr, 0) + 1
        hcs = half_chips(payload)
        x = iq.get(n0, n0 + int(np.ceil(120 * spu)) + 8)
        best = None
        for dt in np.arange(-0.6, 0.61, 0.15):
            r = fit_pulses(x, p0 - n0 + dt, hcs, spu)[3]
            if best is None or r < best[0]:
                best = (r, dt)
        c0 = best[1]
        for dt in np.arange(c0 - 0.12, c0 + 0.121, 0.03):
            r = fit_pulses(x, p0 - n0 + dt, hcs, spu)[3]
            if r < best[0]:
                best = (r, dt)
        G, cus, width, resid, _, nfac = fit_pulses(x, p0 - n0 + best[1], hcs, spu)
        a = float(np.mean(np.abs(G)))
        ph = np.unwrap(np.angle(G))
        ph = ph - np.polyval(np.polyfit(cus, ph, 1), cus)   # carrier and phase removed
        nrel = sigma2 * nfac / a ** 2                       # noise variance of a relative gain, per component
        ad = np.abs(G) / a - 1
        white = max(np.var(np.diff(ph)) / 2 - nrel, 0.0)    # neighbouring pulses, 0.5-2 us apart
        rows.append(dict(addr=addr, snr=snr, ad=ad, resid=resid,
                         amp=max(np.var(ad) - nrel, 0.0), white=white,
                         slow=max(np.var(ph) - nrel - white, 0.0)))
    if not rows:
        return None
    by = {}
    for r in rows:
        by.setdefault(r["addr"], []).append(r)
    # Per aircraft: medians over its frames; then medians over aircraft.
    amp = np.array([np.sqrt(np.median([r["amp"] for r in v])) for v in by.values()])
    white = np.array([np.sqrt(np.median([r["white"] for r in v])) for v in by.values()])
    slow = np.array([np.sqrt(np.median([r["slow"] for r in v])) for v in by.values()])
    return {
        "frames": len(rows),
        "aircraft": len(by),
        "snr_db_p50": float(np.median([r["snr"] for r in rows])),
        "amp_sd": float(np.median(amp)),
        "amp_sd_p90": float(np.percentile(amp, 90)),
        "phase_white_rad": float(np.median(white)),
        "phase_slow_rad": float(np.median(slow)),
        "phase_slow_rad_p90": float(np.percentile(slow, 90)),
        "share_slow_over_0p1": float(np.mean(slow > 0.1)),
        "amp_lag1_corr": float(np.corrcoef(np.concatenate([r["ad"][:-1] for r in rows]),
                                           np.concatenate([r["ad"][1:] for r in rows]))[0, 1]),
        "residual_db_p50": float(10 * np.log10(np.median([r["resid"] for r in rows]))),
    }


# ---- one input -----------------------------------------------------------

def measure(spec, args, workdir, tag):
    path, fmt, rate = open_input(spec, args.rate)
    spu = rate / 1e6
    iq = Iq(path, fmt, int(round(args.offset * rate)), int(round(args.seconds * rate)))
    if iq.count == 0:
        raise SystemExit(f"iq-calib: {spec}: no samples in the window")
    seconds = iq.count / rate
    data, err = run_demod(args.demod, iq, fmt, rate, workdir, tag)
    counts = demod_counts(err)
    tick = 12e6 / rate
    frames, ac = [], []
    for ts, payload, _ in beast_frames(data):
        if len(payload) == 4:
            ac.append(ts / tick - MODE_AC_F2_US * spu)
        else:
            frames.append((ts / tick, payload, 0))
    frames.sort()
    out = {"input": spec, "format": fmt, "rate": rate, "seconds": seconds}

    # traffic
    by_df = {}
    addrs = set()
    per_addr = {}
    for p0, payload, _ in frames:
        df = int(payload[:2], 16) >> 3
        by_df[df] = by_df.get(df, 0) + 1
        if df in (11, 17, 18):
            addrs.add(payload[2:8])
    n_ac = max(len(addrs), 1)
    out["modes_per_s"] = len(frames) / seconds
    out["aircraft"] = len(addrs)
    out["per_df_per_s"] = {f"DF{k}": v / seconds for k, v in sorted(by_df.items())}
    out["per_df_per_aircraft_per_s"] = {f"DF{k}": v / seconds / n_ac for k, v in sorted(by_df.items())}
    out["modeac_clean_per_s"] = len(ac) / seconds
    out["modeac_framing_pairs_per_s"] = counts.get("ac_framing_pairs", 0) / seconds
    out["modeac_garbled_per_s"] = counts.get("ac_garbled", 0) / seconds
    out["preambles_per_s"] = counts.get("preambles", 0) / seconds

    # noise, SNR, carrier
    npow = noise_power(iq)
    out["noise_dbfs"] = float(10 * np.log10(npow))
    snrs, offsets = [], {}
    for p0, payload, _ in frames:
        hcs = half_chips(payload)
        n0 = int(np.floor(p0))
        n = int(np.ceil((8 + 4 * len(payload)) * spu)) + 3
        x = iq.get(n0, n0 + n)
        if len(x) < n:
            continue
        centres = p0 - n0 + (hcs + 0.5) * spu / 2
        idx = np.clip(np.round(centres).astype(int), 0, n - 1)
        snrs.append(10 * np.log10(np.mean(np.abs(x[idx]) ** 2) / npow))
        df = int(payload[:2], 16) >> 3
        if df in (11, 17, 18):
            w = np.zeros(n)
            w[idx] = 1.0
            spec_ = np.abs(np.fft.fft(x * w, 4096))
            k = int(np.argmax(spec_))
            if 0 < k < 4095:  # parabolic refinement
                y0, y1, y2 = spec_[k - 1], spec_[k], spec_[k + 1]
                den = y0 - 2 * y1 + y2
                k = k + (0.5 * (y0 - y2) / den if den != 0 else 0.0)
            f = (k if k < 2048 else k - 4096) / 4096 * rate
            offsets.setdefault(payload[2:8], []).append(f)
    snrs = np.array(snrs)
    out["snr_db_percentiles"] = {f"p{q}": float(np.percentile(snrs, q)) for q in (10, 25, 50, 75, 90)} if len(snrs) else {}
    edges = [-99, 10, 20, 30, 40, 99]
    out["snr_db_bands"] = {f"{edges[i]}-{edges[i + 1]}": float(np.mean((snrs >= edges[i]) & (snrs < edges[i + 1])))
                           for i in range(len(edges) - 1)} if len(snrs) else {}
    meds = [float(np.median(v)) for v in offsets.values() if len(v) >= 5]
    if meds:
        centre, sd = shorth_group(meds)
        meds = np.array(meds)
        above = meds[meds > centre + 30e3]
        out["carrier"] = {"aircraft": len(meds), "group_sd_hz": sd,
                          "share_above_30khz": float(np.mean(meds > centre + 30e3)),
                          "share_below_30khz": float(np.mean(meds < centre - 30e3)),
                          "above_median_hz": float(np.median(above - centre)) if len(above) else None,
                          "above_max_hz": float(np.max(above - centre)) if len(above) else None}

    # overlap: Mode S spans against every decoded span
    spans = [(p0, p0 + (8 + 4 * len(payload)) * spu) for p0, payload, _ in frames]
    spans += [(a, a + MODE_AC_SPAN_US * spu) for a in ac]
    spans.sort()
    starts = np.array([s[0] for s in spans])
    ends = np.array([s[1] for s in spans])
    max_len = float(np.max(ends - starts)) if len(spans) else 0.0
    hit = 0
    for p0, payload, _ in frames:
        e = p0 + (8 + 4 * len(payload)) * spu
        lo = np.searchsorted(starts, p0 - max_len)
        hi = np.searchsorted(starts, e)
        k = np.arange(lo, hi)
        k = k[(ends[k] > p0) & ~((starts[k] == p0) & (ends[k] == e))]
        hit += bool(len(k))
    out["overlap_share"] = hit / max(len(frames), 1)

    over, blocks3 = occupancy(iq, npow, rate)
    out["gated_share"] = counts.get("gated", 0) / iq.count
    out["occupancy_6db"], out["occupancy_10db"], out["occupancy_20db"] = (float(v) for v in over)
    out["blocks_5us_over_3db"] = blocks3
    if args.jitter > 0:
        out["pulses"] = pulse_stats(iq, frames, spu, npow, args.jitter, args.jitter_snr, args.jitter_per_aircraft)
    return out


def fmt_row(results, label, get, spec="{:.3f}"):
    vals = []
    for r in results:
        try:
            v = get(r)
            vals.append("-" if v is None else spec.format(v))
        except (KeyError, TypeError, IndexError):
            vals.append("-")
    return f"{label:<34}" + "".join(f"{v:>16}" for v in vals)


def print_table(results):
    print(f"{'':<34}" + "".join(f"{Path(r['input'].split('@')[0]).name[-15:]:>16}" for r in results))
    rows = [
        ("seconds", lambda r: r["seconds"], "{:.1f}"),
        ("Mode S frames/s", lambda r: r["modes_per_s"], "{:.1f}"),
        ("aircraft (DF11/17/18 addresses)", lambda r: r["aircraft"], "{:d}"),
    ]
    dfs = sorted({k for r in results for k in r["per_df_per_s"]}, key=lambda s: int(s[2:]))
    for df in dfs:
        rows.append((f"  {df} /s per aircraft", lambda r, df=df: r["per_df_per_aircraft_per_s"].get(df, 0.0), "{:.3f}"))
    rows += [
        ("Mode A/C clean replies/s", lambda r: r["modeac_clean_per_s"], "{:.1f}"),
        ("Mode A/C framing pairs/s", lambda r: r["modeac_framing_pairs_per_s"], "{:.0f}"),
        ("Mode A/C garbled pairs/s", lambda r: r["modeac_garbled_per_s"], "{:.0f}"),
        ("Mode S preambles/s", lambda r: r["preambles_per_s"], "{:.0f}"),
        ("noise power dBFS", lambda r: r["noise_dbfs"], "{:.1f}"),
    ]
    for q in (10, 50, 90):
        rows.append((f"SNR p{q} dB", lambda r, q=q: r["snr_db_percentiles"][f"p{q}"], "{:.1f}"))
    for band in ("-99-10", "10-20", "20-30", "30-40", "40-99"):
        rows.append((f"  SNR {band.replace('-99-', '<').replace('40-99', '>=40')} dB share",
                     lambda r, b=band: r["snr_db_bands"][b], "{:.3f}"))
    rows += [
        ("carrier: aircraft (>= 5 frames)", lambda r: r["carrier"]["aircraft"], "{:d}"),
        ("  main group sd kHz", lambda r: r["carrier"]["group_sd_hz"] / 1e3, "{:.1f}"),
        ("  share > group + 30 kHz", lambda r: r["carrier"]["share_above_30khz"], "{:.3f}"),
        ("  share < group - 30 kHz", lambda r: r["carrier"]["share_below_30khz"], "{:.3f}"),
        ("  tail median above group kHz", lambda r: r["carrier"]["above_median_hz"] / 1e3, "{:.0f}"),
        ("overlap share (Mode S)", lambda r: r["overlap_share"], "{:.3f}"),
        ("demod gated share", lambda r: r["gated_share"], "{:.3f}"),
        ("samples > noise + 6 dB", lambda r: r["occupancy_6db"], "{:.4f}"),
        ("samples > noise + 10 dB", lambda r: r["occupancy_10db"], "{:.4f}"),
        ("samples > noise + 20 dB", lambda r: r["occupancy_20db"], "{:.4f}"),
        ("5 us blocks > noise + 3 dB", lambda r: r["blocks_5us_over_3db"], "{:.3f}"),
        ("pulses: frames fitted", lambda r: r["pulses"]["frames"], "{:d}"),
        ("  from aircraft", lambda r: r["pulses"]["aircraft"], "{:d}"),
        ("  frame SNR p50 dB", lambda r: r["pulses"]["snr_db_p50"], "{:.1f}"),
        ("  amplitude sd (p50 aircraft)", lambda r: r["pulses"]["amp_sd"], "{:.3f}"),
        ("  amplitude sd (p90 aircraft)", lambda r: r["pulses"]["amp_sd_p90"], "{:.3f}"),
        ("  phase white rad", lambda r: r["pulses"]["phase_white_rad"], "{:.3f}"),
        ("  phase slow rad (p50 aircraft)", lambda r: r["pulses"]["phase_slow_rad"], "{:.3f}"),
        ("  phase slow rad (p90 aircraft)", lambda r: r["pulses"]["phase_slow_rad_p90"], "{:.3f}"),
        ("  aircraft with slow > 0.1 rad", lambda r: r["pulses"]["share_slow_over_0p1"], "{:.2f}"),
        ("  amplitude lag-1 corr", lambda r: r["pulses"]["amp_lag1_corr"], "{:+.2f}"),
        ("  fit residual / model dB", lambda r: r["pulses"]["residual_db_p50"], "{:.1f}"),
    ]
    for label, get, spec in rows:
        print(fmt_row(results, label, get, spec))


def main():
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--rate", type=float, default=2.4e6, help="raw input sample rate (default 2.4e6)")
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--offset", type=float, default=0.0, help="seconds to skip")
    ap.add_argument("--jitter", type=int, default=100, help="DF17s for the pulse fit (0 = off)")
    ap.add_argument("--jitter-snr", type=float, default=28.0)
    ap.add_argument("--jitter-per-aircraft", type=int, default=3)
    ap.add_argument("--demod", default=str(here.parent / "build" / "release" / "tools" / "adsb-demod"))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not os.access(args.demod, os.X_OK):
        raise SystemExit(f"iq-calib: no adsb-demod at {args.demod} (--demod)")
    with tempfile.TemporaryDirectory() as work:
        results = [measure(spec, args, work, f"in{i}") for i, spec in enumerate(args.inputs)]
    if args.json:
        json.dump(results, sys.stdout, indent=1)
        print()
    else:
        print_table(results)


if __name__ == "__main__":
    main()

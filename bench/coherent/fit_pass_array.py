"""Fit the directed RX1-to-RX2 baseline on shared clean bursts and score unseen aircraft."""
import argparse
from bisect import bisect_left
from collections import Counter
import json
from pathlib import Path
import tempfile

import numpy as np
from scipy.optimize import minimize

from track_pass import (CLOCK, RATE, complex_samples, frames, indexed, near, noise_power,
                        run, sha, tracks_from_union, union)
from measure_pass import measure_event

WAVELENGTH = 299792458 / 1090e6


def local_vectors(site, positions, height_offset):
    """WGS84 displacements in meters from the site to fixes with heights in feet."""
    def ecef(lat, lon, h):
        n = 6378137 / np.sqrt(1 - 6.6943799901413165e-3 * np.sin(lat)**2)
        return np.column_stack(((n+h)*np.cos(lat)*np.cos(lon), (n+h)*np.cos(lat)*np.sin(lon),
                                (n*(1-6.6943799901413165e-3)+h)*np.sin(lat)))
    lat, lon = np.radians(site[:2])
    delta = ecef(*np.radians(positions[:, :2]).T, positions[:, 2]*.3048 + height_offset) - ecef(lat, lon, site[2])
    e = [-np.sin(lon), np.cos(lon), 0]
    n = [-np.sin(lat)*np.cos(lon), -np.sin(lat)*np.sin(lon), np.cos(lat)]
    u = [np.cos(lat)*np.cos(lon), np.cos(lat)*np.sin(lon), np.sin(lat)]
    return delta @ np.array([e, n, u]).T


def directions(site, positions, height_offset):
    """WGS84 sightlines in the east, north, up frame used by the replay."""
    enu = local_vectors(site, positions, height_offset)
    return enu / np.linalg.norm(enu, axis=1)[:, None]


def collect(raw, singles, tools, work, delay):
    tracks, names = tracks_from_union(tools, work, union(*singles))
    times = {k: [fix[0] for fix in fixes] for k, fixes in tracks.items()}
    second = indexed(singles[1])
    result = []
    floors = {}
    for event in union(singles[0]):
        tick, payload, _ = event
        key = payload[2:8]
        t = tick / CLOCK
        if not (24 <= t < 96 and key in times and near(second, event)):
            continue
        j = bisect_left(times[key], t)
        if j == 0 or j == len(times[key]):
            continue
        left, right = tracks[key][j-1:j+1]
        if right[0] == left[0] or right[0] - left[0] > 5:
            continue
        start = int(t // 6) * 6
        if start not in floors:
            floors[start] = [noise_power(complex_samples(ch, (start-1)*RATE, start*RATE)[::8]) for ch in raw]
        snr, phase = measure_event(raw, round(tick / 5), delay, floors[start], None, None)
        if phase is None or any(v is None or v < 10 for v in snr[:2]):
            continue
        f = (t-left[0]) / (right[0]-left[0])
        pos = [a+f*(b-a) for a,b in zip(left[1:],right[1:])]
        result.append((key, pos, phase))
    return result, names


def baseline(angles):
    az, tilt = np.radians(angles[..., 0]), np.radians(angles[..., 1])
    return angles[..., 2, None] * np.stack((np.sin(az)*np.cos(tilt),
                                            np.cos(az)*np.cos(tilt), np.sin(tilt)), axis=-1)


def fit(u, phase, ids, length, flexible):
    # Equal total weight per training aircraft, irrespective of its message rate.
    counts = Counter(ids)
    weights = np.array([1/counts[k]/len(counts) for k in ids])
    z = np.exp(1j*phase) * weights
    k = (2*np.pi/WAVELENGTH) * u

    def resultant(angles):
        return np.exp(-1j*(baseline(angles) @ k.T)) @ z

    widths = (0.9*length, 1.1*length) if flexible else (length,length)
    tilts = np.arange(-90, 91, 4) if flexible else [0]
    lengths = np.linspace(*widths, 7) if flexible else [length]
    grid = np.stack(np.meshgrid(np.arange(0,360,3), tilts, lengths, indexing="ij"), axis=-1).reshape(-1,3)
    scores = np.concatenate([abs(resultant(grid[i:i+64])) for i in range(0,len(grid),64)])
    starts, solutions = [], []
    for i in np.argsort(-scores):
        vector = baseline(grid[i])
        if any(np.linalg.norm(vector - v) < WAVELENGTH / 2 for v in starts):
            continue
        starts.append(vector)
        bounds = [(None,None), (-90,90) if flexible else (0,0), widths]
        opt = minimize(lambda x: -abs(resultant(x)), grid[i], bounds=bounds, method="L-BFGS-B",
                       options={"ftol":1e-12,"gtol":1e-8})
        x = opt.x
        r = resultant(x)
        solutions.append(dict(azDeg=float(x[0]%360), tiltDeg=float(x[1]), spacingM=float(x[2]),
                              offsetDeg=float(np.degrees(np.angle(r))), trainR=float(abs(r)),
                              enuM=baseline(x).tolist()))
        if len(starts) == 24:
            break
    solutions.sort(key=lambda row: -row["trainR"])
    best = solutions[0]
    alternate = next((s for s in solutions if np.linalg.norm(np.subtract(s["enuM"],best["enuM"])) >= WAVELENGTH/2), None)
    return best, alternate, float(np.angle(z.sum()))


def study(events, names, site, target, length, validation=None, include_quarter=True):
    counts = Counter(e[0] for e in events)
    eligible = [e for e in events if counts[e[0]] >= 8]
    if validation is not None:
        if target is not None:
            raise ValueError("choose a held-out recording or a named aircraft")
        test_counts = Counter(e[0] for e in validation)
        held = [e for e in validation if test_counts[e[0]] >= 8]
        test_ids = {e[0] for e in held}
        eligible = [e for e in eligible if e[0] not in test_ids]
        test = np.arange(len(eligible) + len(held)) >= len(eligible)
        eligible.extend(held)
    else:
        keys = sorted({e[0] for e in eligible})
        if target:
            if target not in keys:
                raise ValueError("requested holdout has fewer than eight usable replies")
            test_ids = {key for key in keys if key == target or (include_quarter and int(key,16)%4 == 0)}
        else:
            # Choose by identity alone. Keep a test aircraft even in small fleets.
            test_ids = set(keys[::4])
        test = np.array([e[0] in test_ids for e in eligible], dtype=bool)
    ids = np.array([e[0] for e in eligible])
    if not test.any():
        raise ValueError("need a held-out aircraft with at least eight usable replies")
    u = directions(site["rx1"], np.array([e[1] for e in eligible]), site["baroToEllipsoidOffsetM"])
    phase = np.radians([e[2] for e in eligible])
    if len(set(ids[~test])) < 2:
        raise ValueError("need multiple training aircraft")
    report = {"trainAircraft":len(set(ids[~test])), "testAircraft":len(set(ids[test])),
              "trainBursts":int(sum(~test)), "testBursts":int(sum(test)), "models":{}}
    for model, flexible in [("levelNominal",False), ("freeTilt",True)]:
        best, alternate, null_phase = fit(u[~test],phase[~test],ids[~test],length,flexible)
        prediction = np.radians(best["offsetDeg"]) + (2*np.pi/WAVELENGTH)*(u @ best["enuM"])
        def errors(expected):
            return np.abs(np.degrees(np.angle(np.exp(1j*(phase-expected)))))
        err, control = errors(prediction), errors(null_phase)
        rows = {}
        for key in sorted(set(ids[test])):
            mask = ids == key
            rows[key] = dict(name=names.get(key,''), n=int(sum(mask)), medianDeg=float(np.median(err[mask])),
                             p90Deg=float(np.percentile(err[mask],90)), constantDeg=float(np.median(control[mask])))
        report["models"][model] = dict(best=best, competing=alternate, heldOut=rows,
                                       medianOfAircraftDeg=float(np.median([v['medianDeg'] for v in rows.values()])),
                                       constantMedianOfAircraftDeg=float(np.median([v['constantDeg'] for v in rows.values()])))
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("rx1","rx2","tools","report","site","output"):
        p.add_argument(name,type=Path)
    p.add_argument("--holdout", default="AA46CB")
    p.add_argument("--spacing-m", type=float, default=3.048)
    a = p.parse_args()
    if not 0 < a.spacing_m <= 10:
        p.error("expected an approximate baseline length in (0,10] m")
    report, site = [json.loads(path.read_text()) for path in (a.report,a.site)]
    paths = [a.rx1,a.rx2]
    demod = a.tools / "adsb-demod"
    if (report["rate"] != RATE or [sha(q) for q in paths] != report["inputs"] or
            site["inputs"] != report["inputs"] or sha(demod) != report["decoderSha256"]):
        raise ValueError("capture, survey binding or decoder differs from report")
    raw = [np.memmap(q,dtype="<i2",mode="r").reshape(-1,2) for q in paths]
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        singles = []
        for i,path in enumerate(paths):
            out = work / f"rx{i+1}.beast"
            run(demod,path,"--format","sc16q11","--rate",str(RATE),"--weak-bits","0","--beast",out)
            singles.append(frames(out))
        data, names = collect(raw,singles,a.tools,work,report["rx2DelaySamples"])
    result = study(data,names,site,a.holdout.upper(),a.spacing_m)
    result.update(inputs=report["inputs"], decoderSha256=sha(demod), siteSha256=sha(a.site),
                  holdout=a.holdout.upper(), nominalSpacingM=a.spacing_m)
    a.output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")

"""Compare both lab antenna assignments on two sessions of paired ADS-B reports."""
import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
from scipy.fft import fft2
from scipy.ndimage import maximum_filter
from scipy.optimize import minimize

from analyze_recording import save_report
from fit_pass_array import WAVELENGTH, directions, local_vectors
from fit_recording import pilots
from track_pass import sha


@dataclass
class Bursts:
    ids: np.ndarray
    u: np.ndarray
    phase: np.ndarray

    def excluding(self, aircraft):
        keep = ~np.isin(self.ids, list(aircraft))
        return Bursts(self.ids[keep], self.u[keep], self.phase[keep])

    def phasors(self):
        # Equal weight per aircraft even when it appears in several files.
        names, index, counts = np.unique(self.ids, return_inverse=True, return_counts=True)
        return np.exp(1j * self.phase) / (len(names) * counts[index])


def session(reports, site, used):
    rows = []
    for report in reports:
        if len(set(report["inputs"])) != 2 or used.intersection(report["inputs"]):
            raise ValueError("expected distinct, non-reused IQ channels")
        used.update(report["inputs"])
        events = pilots(report)
        counts = Counter(key for key, _, _ in events)
        rows.extend(event for event in events if counts[event[0]] >= 8)
    if len({row[0] for row in rows}) < 4:
        raise ValueError("need at least four eligible aircraft per session")
    ids, pos, phase = map(np.asarray, zip(*rows))
    u = directions(site["rx1"], pos, site["baroToEllipsoidOffsetM"])
    if not (np.isfinite(u).all() and np.isfinite(phase).all()):
        raise ValueError("non-finite sightline or phase")
    return Bursts(ids, u, np.radians(phase))


# Search both halves of a horizontal annulus. The photo bearing labels the
# halves, without imposing either the photo distance or the old nominal length.
MIN_R, MAX_R, MAX_UP = 2., 5., 2.
K = 2 * np.pi / WAVELENGTH


def coarse_grid(u, phasors):
    """Approximate the circular sum on a 3D grid to locate phase-wrap aliases."""
    n, step = 512, 1 / 16
    bins = np.rint(u[:, :2] * (n * step / WAVELENGTH)).astype(int) % n
    axis = np.arange(-int(MAX_R / step), int(MAX_R / step) + 1)
    crop = np.ix_(axis % n, axis % n)
    heights = np.linspace(-MAX_UP, MAX_UP, 21)
    scores = []
    for height in heights:
        # Fourier frequency indexes displacement. Only the seed search bins
        # horizontal directions. Refinement uses the original sightlines.
        grid = np.zeros((n, n), np.complex64)
        np.add.at(grid, tuple(bins.T), phasors * np.exp(-1j * K * height * u[:, 2]))
        scores.append(abs(fft2(grid)[crop]))
    east, north = np.meshgrid(axis * step, axis * step, indexing="ij")
    return np.array(scores), heights, np.hypot(east, north), np.arctan2(east, north)


def refine(k, phasors, grid, center):
    scores, heights, radius, az = grid
    angle = np.angle(np.exp(1j * (az - center)))
    valid = (radius >= MIN_R) & (radius <= MAX_R) & (abs(angle) <= np.pi / 2)
    ranked = np.where(valid, scores, -1.)
    peaks = np.argwhere((ranked == maximum_filter(ranked, size=3)) & valid)
    order = np.argsort(-ranked[tuple(peaks.T)])[:12]

    def vector(params):
        r, theta, up = params
        return np.array([r * np.sin(theta), r * np.cos(theta), up])

    def objective(params):
        # Profile out one unknown hardware phase by maximizing the magnitude.
        enu = vector(params)
        east, north = enu[:2]
        q = phasors * np.exp(-1j * (k @ enu))
        c = q.sum()
        grad = -np.imag(q * np.exp(-1j * np.angle(c))) @ k
        return -abs(c), [(east * grad[0] + north * grad[1]) / params[0],
                         north * grad[0] - east * grad[1], grad[2]]

    bounds = [(MIN_R, MAX_R), (center - np.pi/2, center + np.pi/2), (-MAX_UP, MAX_UP)]
    solutions = []
    for h, i, j in peaks[order]:
        start = [radius[i, j], center + angle[i, j], heights[h]]
        fit = minimize(objective, start, jac=True, bounds=bounds, method="L-BFGS-B")
        if fit.success:
            solutions.append(fit)
    if not solutions:
        raise ValueError("antenna search did not converge")
    return vector(min(solutions, key=lambda fit: fit.fun).x)


def full_rank(train):
    return np.linalg.matrix_rank(train.u - train.u.mean(axis=0)) == 3


def fit_orders(train, ab_deg):
    if not full_rank(train):
        raise ValueError("insufficient direction diversity for a 3D fit with phase offset")
    phasors = train.phasors()
    grid = coarse_grid(train.u, phasors)
    k = K * train.u
    vectors = {name: refine(k, phasors, grid, np.radians(ab_deg) + shift)
               for name, shift in [("AtoB", 0), ("BtoA", np.pi)]}
    winner = max(vectors, key=lambda name: abs(phasors @ np.exp(-1j * (k @ vectors[name]))))
    return vectors, winner


def score(train, test, vector):
    c = (train.phasors() * np.exp(-1j * K * (train.u @ vector))).sum()
    residual = test.phase - K * (test.u @ vector) - np.angle(c)
    errors = np.abs(np.degrees(np.angle(np.exp(1j * residual))))
    medians = np.array([np.median(errors[test.ids == key]) for key in np.unique(test.ids)])
    horizontal = np.linalg.norm(vector[:2])
    return dict(enuM=vector.tolist(), horizontalM=float(horizontal),
                azDeg=float(np.degrees(np.arctan2(*vector[:2])) % 360) if horizontal else None,
                offsetDeg=float(np.degrees(np.angle(c))), trainR=float(abs(c)),
                medianOfAircraftDeg=float(np.median(medians)),
                p90OfAircraftDeg=float(np.percentile(medians, 90)))


def transfer(train, other, ab_deg):
    test = other.excluding(set(train.ids))
    if not len(test.ids):
        raise ValueError("no unseen aircraft to score")
    # Choose solely on training, then check the exact reversal with its own offset.
    vectors, winner = fit_orders(train, ab_deg)
    models = {name: score(train, test, v) for name, v in vectors.items()}
    models["reversed"] = score(train, test, -vectors[winner])
    models["constant"] = score(train, test, np.zeros(3))
    # Repeat the entire search to reveal switches between phase-wrap aliases.
    # These overlapping subsets are a sensitivity check, not independent trials.
    subsets = []
    for group in np.array_split(np.unique(train.ids), 4):
        subset = train.excluding(group)
        if not full_rank(subset):
            subsets.append(dict(unscored="insufficient direction diversity"))
            continue
        fits, best = fit_orders(subset, ab_deg)
        subsets.append(dict(order=best, **score(subset, test, fits[best])))
    return dict(trainAircraft=len(set(train.ids)), trainBursts=len(train.ids),
                testAircraft=len(set(test.ids)), testBursts=len(test.ids),
                bestTrainingOrder=winner, models=models, leaveQuarterOut=subsets)


def doppler_sign(report, site):
    """Check I/Q polarity via within-aircraft changes in observed carrier frequency."""
    ratios = [[], []]
    for track in report["tracks"].values():
        if len(track["fixes"]) < 2:
            continue
        fixes = np.array(track["fixes"])
        times = fixes[:, 0]
        enu = local_vectors(site["rx1"], fixes[:, 1:], site["baroToEllipsoidOffsetM"])
        ranges = np.linalg.norm(enu, axis=1)
        for channel in range(2):
            rows = [(e["tick"] / report["clockHz"], c["offsetHz"])
                    for e in track["events"] if "carriers" in e
                    if (c := e["carriers"][channel]) and c["coherence"] >= .9]
            if len(rows) < 30:
                continue
            t, hz = np.array(rows).T
            valid = (t-3 >= times[0]) & (t+3 <= times[-1])
            for i in np.flatnonzero(np.diff(times) > 5):
                valid &= (t+3 <= times[i]) | (t-3 >= times[i+1])
            if valid.sum() < 30:
                continue
            t, hz = t[valid], hz[valid]
            # Approach raises the received frequency for positive-frequency IQ.
            fd = (np.interp(t-3, times, ranges) - np.interp(t+3, times, ranges)) / (6 * WAVELENGTH)
            lo, hi = np.percentile(fd, [20, 80])
            if hi - lo >= 200:
                delta_hz = np.median(hz[fd >= hi]) - np.median(hz[fd <= lo])
                delta_fd = np.median(fd[fd >= hi]) - np.median(fd[fd <= lo])
                ratios[channel].append(delta_hz / delta_fd)
    return [dict(aircraft=len(r), positive=int(np.count_nonzero(np.array(r) > 0)),
                 medianRatio=float(np.median(r)) if r else None) for r in ratios]


def analyze(reference, comparison, site, ab_deg):
    if reference["inputs"] != site["inputs"]:
        raise ValueError("site must identify the ordered reference channels")
    if not 0 <= ab_deg < 360:
        raise ValueError("expected an A-to-B bearing in [0, 360) degrees true")
    used = set()
    first = session([reference], site, used)
    second = session(comparison, site, used)
    return dict(abDeg=ab_deg, referenceDopplerSign=doppler_sign(reference, site),
                referenceToComparison=transfer(first, second, ab_deg),
                comparisonToReference=transfer(second, first, ab_deg))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path, help="paired RF JSON with optional carrier fits")
    parser.add_argument("--comparison", required=True, type=Path, nargs="+", help="one other session, in paired RF JSON files")
    parser.add_argument("--site", required=True, type=Path, help="site JSON bound to reference channel hashes")
    parser.add_argument("--ab-deg", required=True, type=float, help="approximate A to B bearing clockwise from true north")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        sources = [args.site, args.reference, *args.comparison]
        result = analyze(json.loads(args.reference.read_text()),
                         (json.loads(p.read_text()) for p in args.comparison),
                         json.loads(args.site.read_text()), args.ab_deg)
        result.update(siteSha256=sha(args.site), referenceSha256=sha(args.reference),
                      comparisonSha256=[sha(p) for p in args.comparison])
        save_report(args.output, result, sources)
    except (ValueError, OSError, KeyError) as error:
        parser.error(str(error))

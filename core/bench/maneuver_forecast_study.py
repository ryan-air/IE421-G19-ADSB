"""Paired synthetic outage study. Run with Python 3 and NumPy 2.x."""

import argparse

import numpy as np


DT = 0.5
TURN_START = 20
TURN_END = 40
CUTOFFS = {18: "entry", 28: "middle", 38: "exit", 44: "after"}
AGES = (1, 3, 6, 10, 12)
# State order: east, north, east velocity, north velocity.
SIGMAS = np.array([12., 12., 1.5, 1.5])
def process_noise(dt):
    return 9 * np.kron([[dt**3 / 3, dt**2 / 2], [dt**2 / 2, dt]], np.eye(2))


PROCESS_NOISE = process_noise(DT)


def transitions(rates, dt=DT):
    matrices = []
    for rate in np.deg2rad(rates):
        angle = rate * dt
        rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
        along = np.sin(angle) / rate if rate else dt
        across = (1 - np.cos(angle)) / rate if rate else 0.
        displacement = np.array([[along, -across], [across, along]])
        matrices.append(np.block([[np.eye(2), displacement], [np.zeros((2, 2)), rotation]]))
    return np.array(matrices)


def step(bank, dynamics, switching, noise=PROCESS_NOISE):
    """Mix the mode-conditioned Gaussians before each half-second prediction."""
    states, covs, weights = bank
    joint = weights[:, :, None] * switching
    priors = joint.sum(axis=1)
    mix = joint / priors[:, None, :]
    centers = np.einsum('bij,bik->bjk', mix, states)
    delta = states[:, :, None, :] - centers[:, None, :, :]
    mixed_cov = np.einsum('bij,bikl->bjkl', mix, covs)
    mixed_cov += np.einsum('bij,bijk,bijl->bjkl', mix, delta, delta)
    return ((dynamics @ centers[..., None])[..., 0],
            dynamics @ mixed_cov @ dynamics.transpose(0, 2, 1) + noise, priors)


def observe(bank, measurement, axes):
    states, covs, priors = bank
    innovation = measurement[:, None, :] - states[:, :, axes]
    noise = np.diag(SIGMAS[axes]**2)
    residual_cov = covs[:, :, axes, axes] + noise
    gain = covs[:, :, :, axes] @ np.linalg.inv(residual_cov)
    states = states + (gain @ innovation[..., None])[..., 0]
    covs = covs - gain @ covs[:, :, axes, :]
    distance = (innovation[..., None, :] @ np.linalg.solve(residual_cov, innovation[..., None]))[..., 0, 0]
    log_weights = np.log(priors) - 0.5 * (distance + np.linalg.slogdet(residual_cov)[1])
    weights = np.exp(log_weights - log_weights.max(axis=1, keepdims=True))
    return states, covs, weights / weights.sum(axis=1, keepdims=True)


def make_tracks(rng, rates):
    # Independent reference: analytical circular arc bracketed by two straight legs.
    speed = rng.uniform(70, 230, len(rates))
    heading = rng.uniform(-np.pi, np.pi, len(rates))
    omega = np.deg2rad(rates)
    def travel(angle):
        return np.column_stack((np.cos(angle), np.sin(angle)))

    timeline = []
    for time in np.arange(0, 60 + DT, DT):
        dur = np.clip(time - TURN_START, 0, TURN_END - TURN_START)
        end = heading + omega * dur
        # sinc form is continuous for the straight-flight controls.
        arc = speed * dur * np.sinc(omega * dur / (2 * np.pi))
        position = travel(heading) * (speed * min(time, TURN_START))[:, None]
        position += travel((heading + end) / 2) * arc[:, None]
        position += travel(end) * (speed * max(time - TURN_END, 0))[:, None]
        timeline.append(np.column_stack((position, travel(end) * speed[:, None])))
    return np.array(timeline)


def model_configs(turn_entry, gentle_modes=False):
    mode_rates = [0, -2, 2, -1, 1] if gentle_modes else [0, -2, 2]
    turns = len(mode_rates) - 1
    switching = np.eye(len(mode_rates)) * .965
    switching[1:, 0] = .035
    switching[0] = [1 - turn_entry] + [turn_entry / turns] * turns
    return [
        ("CV", [0], [[1.]], [1.]),
        ("IMM", mode_rates, switching, [.98] + [.02 / turns] * turns),
    ]


def run(seed, per_rate, turn_entry=.02, gentle_modes=False):
    rng = np.random.default_rng(seed)
    rates = np.repeat([0, -1, 1, -2, 2, -3, 3], per_rate)
    truth = make_tracks(rng, rates)
    data = truth + rng.normal(size=truth.shape) * SIGMAS
    for model, mode_rates, switching, prior in model_configs(turn_entry, gentle_modes):
        dynamics = transitions(mode_rates)
        n, modes = len(rates), len(mode_rates)
        states = np.zeros((n, modes, 4))
        states[:, :, :2] = data[0, :, None, :2]
        covs = np.tile(np.diag([144, 144, 10000, 10000]), (n, modes, 1, 1))
        bank = states, covs, np.tile(prior, (n, 1))
        declarations = [np.zeros(n)]
        prev_direction = np.zeros(n)
        for tick in range(1, len(truth)):
            bank = step(bank, dynamics, switching)
            axes = slice(2, 4) if tick % 2 else slice(0, 2)
            bank = observe(bank, data[tick, :, axes], axes)
            if model == "IMM":
                weights = bank[2]
                left = weights[:, np.asarray(mode_rates) < 0].sum(axis=1)
                right = weights[:, np.asarray(mode_rates) > 0].sum(axis=1)
                direction = np.where(left >= .8, -1, np.where(right >= .8, 1, 0))
                declarations.append(np.where(direction == prev_direction, direction, 0))
                prev_direction = direction
            if tick * DT not in CUTOFFS:
                continue
            forecast = bank
            for offset in range(1, int(max(AGES) / DT) + 1):
                age = offset * DT
                if age > 10:
                    if age in AGES:
                        for rate in np.unique(rates):
                            print(f"forecast,{model},{rate},{CUTOFFS[tick * DT]},{age:g},0,,,")
                    continue
                forecast = step(forecast, dynamics, switching)
                if age not in AGES:
                    continue
                states, covs, weights = forecast
                positions = states[:, :, :2]
                center = np.einsum('bm,bmd->bd', weights, positions)
                delta = positions - center[:, None, :]
                covariance = np.einsum('bm,bmij->bij', weights, covs[:, :, :2, :2])
                covariance += np.einsum('bm,bmi,bmj->bij', weights, delta, delta)
                err = truth[tick + offset, :, :2] - center
                squared = (err[:, None, :] @ np.linalg.solve(covariance, err[:, :, None]))[:, 0, 0]
                radius = np.sqrt(5.991465) * np.linalg.det(covariance)**.25
                for rate in np.unique(rates):
                    mask = rates == rate
                    print(f"forecast,{model},{rate},{CUTOFFS[tick * DT]},{age:g},{mask.sum()},"
                          f"{np.percentile(np.linalg.norm(err[mask], axis=1),95):.3f},"
                          f"{np.mean(squared[mask] <= 5.991465):.4f},{np.median(radius[mask]):.3f}")
        if model == "IMM":
            report_detections(np.array(declarations), rates)


def report_detections(declared, rates):
    start, end = int(TURN_START / DT), int(TURN_END / DT)
    straight = declared[int(10 / DT):, rates == 0]
    prev = declared[int(10 / DT) - 1:-1, rates == 0]
    calls = ((straight != 0) & (straight != prev)).sum()
    hours = (len(straight) - 1) * DT * straight.shape[1] / 3600
    print(f"# straight_control_events={calls} exposure_h={hours:.4f} events_per_h={calls/hours:.3f}")
    for rate in np.unique(rates[rates != 0]):
        selected = declared[:, rates == rate]
        correct = selected[start:end] == np.sign(rate)
        seen = correct.any(axis=0)
        delay = np.argmax(correct[:, seen], axis=0) * DT
        # Measure clearance only for tracks still declared in the correct turn at exit.
        active = selected[end - 1] == np.sign(rate)
        cleared = selected[end:, active] == 0
        exits = cleared.any(axis=0)
        clearance = np.argmax(cleared[:, exits], axis=0) * DT
        onset = np.median(delay) if len(delay) else float("nan")
        exit_delay = np.median(clearance) if len(clearance) else float("nan")
        print(f"# rate={rate} detected={seen.sum()}/{len(seen)} median_onset_s={onset:g} "
              f"cleared={exits.sum()}/{active.sum()} median_clearance_s={exit_delay:g}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--per-rate", type=int, default=64)
    parser.add_argument("--turn-entry", type=float, default=.02, help="probability of leaving straight flight per half second")
    parser.add_argument("--gentle-modes", action="store_true", help="include turns at ±1 degree/second")
    args = parser.parse_args()
    if not 0 < args.turn_entry < 1 or args.per_rate < 1:
        parser.error("turn-entry must lie between zero and one and per-rate must be positive")
    print("kind,model,rate_deg_s,cutoff,age_s,available,p95_m,coverage95,median_equal_area_radius_m")
    run(args.seed, args.per_rate, args.turn_entry, args.gentle_modes)

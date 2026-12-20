"""Conditional paired address bootstrap for existing transfer predictions."""
import numpy as np


def paired(address, change):
    if not len(address) or not np.isfinite(change).all():
        raise ValueError('expected finite paired errors')
    ids, inverse = np.unique(address, return_inverse=True)
    means = np.bincount(inverse, weights=change) / np.bincount(inverse)
    result = dict(addresses=len(ids), windows=len(change),
                  improved=int((means < 0).sum()), worse=int((means > 0).sum()),
                  unchanged=int((means == 0).sum()), delta_m=float(means.mean()))
    if len(ids) >= 10:
        sample = np.random.default_rng(421).choice(means, (2000, len(ids)))
        result['ci95_m'] = np.quantile(sample.mean(axis=1), [.025, .975]).tolist()
    return result


def contrasts(rows, errors):
    result = dict(quality=paired(rows[:, 2], errors[:, 4]-errors[:, 3]))
    result['quality_counts'] = {int(q): int((rows[:, 6] == q).sum())
                                for q in np.unique(rows[:, 6])}
    result['hybrid_minus_kalman_by_group'] = {}
    for group in np.unique(rows[:, 3]):
        selected = rows[:, 3] == group
        result['hybrid_minus_kalman_by_group'][int(group)] = paired(
            rows[selected, 2], errors[selected, 3]-errors[selected, 0])
    return result

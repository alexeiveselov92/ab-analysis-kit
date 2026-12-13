"""m15 MTH-3 — the A/A reading that decided against ``ci: bca`` (re-runnable).

Self-contained on purpose (numpy + scipy.special only): the option was measured
and NOT shipped, so this script must not import abkit code that does not exist.
The BCa here is the textbook one — the same z0 (ties half), the same
multi-sample jackknife acceleration and the same adjusted levels as
``scipy.stats.bootstrap(method="BCa")`` (checked against scipy's
``_bca_interval`` on identical replicates: levels agree to 2e-16).

Two arms are drawn from ONE distribution, so the true effect is zero. Each draw
is bootstrapped ONCE (index resampling, the ``bootstrap`` method's scheme) and
both intervals are read off the SAME replicates, so the two columns differ only
by the interval rule. Reported per cell: the false-positive rate at α = 0.05,
the share of false positives below zero (STAT-2's sign column), and — the
mechanism — how often a BCa false positive has an acceleration of the SAME sign
as the estimate.

    PYTHONPATH=. python docs/research/2026-12-m15-methods-aa/aa_bca.py > \
        docs/research/2026-12-m15-methods-aa/aa_bca.json
"""

from __future__ import annotations

import json

import numpy as np
from scipy.special import ndtr, ndtri

ALPHA = 0.05
ITERATIONS = 4_000
N_SAMPLES = 1_000
SEED = 20261213

#: (label, n per arm, distribution, sigma, relative)
CELLS = [
    ("normal n=30", 30, "normal", 1.0, False),
    ("lognormal σ=1.0 n=20", 20, "lognormal", 1.0, False),
    ("lognormal σ=1.5 n=40", 40, "lognormal", 1.5, False),
    ("lognormal σ=1.5 n=200", 200, "lognormal", 1.5, False),
    ("lognormal σ=1.5 n=40, relative", 40, "lognormal", 1.5, True),
]


def effect(m1, m2, relative):
    return m2 / m1 - 1.0 if relative else m2 - m1


def acceleration(c, t, relative):
    """Efron's multi-sample jackknife acceleration (scipy's formula)."""
    num = den = 0.0
    for arm, other in ((c, t), (t, c)):
        n = arm.size
        loo = (arm.sum() - arm) / (n - 1)
        theta = (
            effect(loo, other.mean(), relative) if arm is c else effect(other.mean(), loo, relative)
        )
        u = (n - 1) * (theta.mean() - theta)
        num += (u**3).sum() / n**3
        den += (u**2).sum() / n**2
    return num / (6.0 * den**1.5)


def bca_bounds(boot, est, a):
    share = (np.count_nonzero(boot < est) + np.count_nonzero(boot <= est)) / (2.0 * boot.size)
    if not 0.0 < share < 1.0 or not np.isfinite(a):
        return None
    z0 = ndtri(share)
    levels = []
    for z in (ndtri(ALPHA / 2), ndtri(1 - ALPHA / 2)):
        w = z0 + z
        levels.append(ndtr(z0 + w / (1 - a * w)) if 1 - a * w > 0 else (1.0 if a > 0 else 0.0))
    return np.quantile(boot, levels)


def run() -> dict:
    rng = np.random.default_rng(SEED)
    cells = []
    for label, n, dist, sigma, relative in CELLS:
        sampler = rng.lognormal if dist == "lognormal" else rng.normal
        hits = {"percentile": 0, "bca": 0}
        below = {"percentile": 0, "bca": 0}
        same_sign = undefined = 0
        for _ in range(ITERATIONS):
            c, t = sampler(0.0, sigma, n), sampler(0.0, sigma, n)
            est = effect(c.mean(), t.mean(), relative)
            ic = rng.integers(0, n, size=(N_SAMPLES, n))
            it = rng.integers(0, n, size=(N_SAMPLES, n))
            boot = effect(c[ic].mean(axis=1), t[it].mean(axis=1), relative)
            a = acceleration(c, t, relative)
            bounds = {
                "percentile": np.quantile(boot, [ALPHA / 2, 1 - ALPHA / 2]),
                "bca": bca_bounds(boot, est, a),
            }
            if bounds["bca"] is None:
                undefined += 1
                continue
            for rule, (low, high) in bounds.items():
                if low > 0 or high < 0:
                    hits[rule] += 1
                    below[rule] += high < 0
                    if rule == "bca":
                        same_sign += np.sign(a) == np.sign(est)
        cells.append(
            {
                "cell": label,
                **{f"fpr_{r}": round(hits[r] / ITERATIONS, 4) for r in hits},
                **{
                    f"negative_share_{r}": round(below[r] / hits[r], 3) if hits[r] else None
                    for r in hits
                },
                "bca_fp_with_acceleration_on_the_estimate_side": (
                    round(same_sign / hits["bca"], 3) if hits["bca"] else None
                ),
                "bca_undefined": undefined,
            }
        )
    se = float(np.sqrt(ALPHA * (1 - ALPHA) / ITERATIONS))
    return {
        "alpha": ALPHA,
        "iterations": ITERATIONS,
        "n_samples": N_SAMPLES,
        "seed": SEED,
        "fpr_standard_error": round(se, 4),
        "cells": cells,
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))

"""m15 MTH-5 / D7 — does CUPED's in-sample θ cost coverage at small n?

abkit's covariate is a pre-period render, so CUPAC's leakage case (a model fit on
the outcome period) cannot arise through the covariate role. What remains is
θ's in-sample optimism: θ is estimated on the very arms it adjusts, an O(1/n)
effect cross-fitting would remove. This measures it the only way that settles
it: on an exact null, ``cuped-t-test`` beside ``t-test`` on the SAME draws under
the SAME reference. If CUPED's false-positive rate exceeds the t-test's by more
than noise, cross-fitting is worth building; if not, D7 drops it.

The outcome is ``ρ·x + √(1−ρ²)·e`` with ``x`` the covariate, so CUPED removes a
``ρ²`` share of the variance — the setting where θ matters most.

    PYTHONPATH=. python docs/research/2026-12-m15-methods-aa/aa_cuped.py > \
        docs/research/2026-12-m15-methods-aa/aa_cuped.json
"""

from __future__ import annotations

import json
import warnings

import numpy as np

from abkit.stats import create_method
from abkit.stats.samples import Sample

ALPHA = 0.05
ITERATIONS = 10_000
SEED = 20261213
RHO = 0.8

#: (label, n per arm, distribution)
CELLS = [
    ("n=10/10 normal", 10, "normal"),
    ("n=20/20 normal", 20, "normal"),
    ("n=50/50 normal", 50, "normal"),
    ("n=200/200 normal", 200, "normal"),
    ("n=30/30 lognormal", 30, "lognormal"),
]


def _arm(rng, n, dist):
    x = rng.normal(0.0, 1.0, n)
    y = RHO * x + np.sqrt(1.0 - RHO**2) * rng.normal(0.0, 1.0, n)
    if dist == "lognormal":
        x, y = np.exp(x), np.exp(y)
    return Sample(y, cov_array=x, name="arm")


def run() -> dict:
    # the legacy low-correlation guard fires on small draws; it is not a result
    warnings.simplefilter("ignore")
    rng = np.random.default_rng(SEED)
    methods = {
        (name, ref): create_method(
            name, alpha=ALPHA, params={"test_type": "absolute", "reference": ref}
        )
        for name in ("t-test", "cuped-t-test")
        for ref in ("normal", "student")
    }
    cells = []
    for label, n, dist in CELLS:
        hits = dict.fromkeys(methods, 0)
        below = dict.fromkeys(methods, 0)
        for _ in range(ITERATIONS):
            a, b = _arm(rng, n, dist), _arm(rng, n, dist)
            for key, method in methods.items():
                r = method.from_samples(a, b)
                if r.pvalue < ALPHA:
                    hits[key] += 1
                    below[key] += r.effect < 0
        row = {"cell": label}
        for (name, ref), count in hits.items():
            row[f"fpr_{name}_{ref}"] = round(count / ITERATIONS, 4)
            row[f"negative_share_{name}_{ref}"] = (
                round(below[(name, ref)] / count, 3) if count else None
            )
        cells.append(row)
    se = float(np.sqrt(ALPHA * (1 - ALPHA) / ITERATIONS))
    return {
        "alpha": ALPHA,
        "iterations": ITERATIONS,
        "rho": RHO,
        "seed": SEED,
        "fpr_standard_error": round(se, 4),
        "cells": cells,
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))

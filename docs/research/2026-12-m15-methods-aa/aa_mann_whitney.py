"""m15 MTH-2 — the A/A reading for ``mann-whitney`` (re-runnable, memory-bounded).

For each cell, two arms drawn under H0: P(T > C) = P(T < C) — the null Cliff's δ
tests. Scored through ``abkit.stats.rank.mann_whitney.cliffs_delta`` and the same
Brunner–Munzel rule the method applies (Welch–Satterthwaite t), beside scipy's textbook ``mannwhitneyu`` (the
PERMUTATION variance, asymptotic, tie-corrected) on the same draws. The cells
with unequal spreads are the ones that separate the two: a permutation variance
is exact only when the two distributions are identical.

    PYTHONPATH=. python docs/research/2026-12-m15-methods-aa/aa_mann_whitney.py > \
        docs/research/2026-12-m15-methods-aa/aa_mann_whitney.json
"""

from __future__ import annotations

import json

import numpy as np
from scipy import stats as sps

from abkit.stats.rank.mann_whitney import cliffs_delta

ALPHA = 0.05
ITERATIONS = 20_000
SEED = 20261213

#: (label, n_control, n_treatment, draw_control, draw_treatment). Every pair has
#: P(T > C) = 1/2: identical distributions, or two symmetric ones about one centre.
CELLS = [
    ("n=20/20 identical normal", 20, 20, ("normal", 1.0), ("normal", 1.0)),
    ("n=100/100 identical lognormal", 100, 100, ("lognormal", 1.0), ("lognormal", 1.0)),
    ("n=50/50 sd 1 vs 3, same centre", 50, 50, ("normal", 1.0), ("normal", 3.0)),
    ("n=30/120 sd 1 vs 3, same centre", 30, 120, ("normal", 1.0), ("normal", 3.0)),
    ("n=120/30 sd 1 vs 3, same centre", 120, 30, ("normal", 1.0), ("normal", 3.0)),
    ("n=200/200 rounded counts (ties)", 200, 200, ("poisson", 2.0), ("poisson", 2.0)),
]


def _draw(rng, n, spec):
    kind, scale = spec
    if kind == "lognormal":
        return rng.lognormal(0.0, scale, n)
    if kind == "poisson":
        return rng.poisson(scale, n).astype(float)
    return rng.normal(0.0, scale, n)


def run() -> dict:
    rng = np.random.default_rng(SEED)
    cells = []
    for label, n1, n2, spec1, spec2 in CELLS:
        ours = textbook = below = 0
        for _ in range(ITERATIONS):
            c, t = _draw(rng, n1, spec1), _draw(rng, n2, spec2)
            estimate, df = cliffs_delta(c, t)
            if df is not None and abs(estimate.effect) > sps.t.ppf(1 - ALPHA / 2, df) * np.sqrt(
                estimate.var
            ):
                ours += 1
                below += estimate.effect < 0
            textbook += sps.mannwhitneyu(t, c, alternative="two-sided").pvalue < ALPHA
        fpr = ours / ITERATIONS
        cells.append(
            {
                "cell": label,
                "fpr_mann_whitney": round(fpr, 4),
                "fpr_textbook_mwu": round(textbook / ITERATIONS, 4),
                "se": round(float(np.sqrt(ALPHA * (1 - ALPHA) / ITERATIONS)), 4),
                "negative_share": round(below / ours, 3) if ours else None,
            }
        )
    return {"alpha": ALPHA, "iterations": ITERATIONS, "seed": SEED, "cells": cells}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))

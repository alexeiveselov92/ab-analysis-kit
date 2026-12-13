"""m15 MTH-1 — the A/A reading for ``reference: student`` (re-runnable, memory-bounded).

For each cell: two arms drawn from ONE distribution (an exact null), scored through
the batch kernel ``TTest.from_suffstats_array`` under ``reference: normal`` and
``reference: student``; reported are the FPR (= 1 − coverage at the null) and the
share of false positives below zero (STAT-2's sign column). Arms are generated in
chunks of ``CHUNK`` iterations so no array exceeds a few MB.

    PYTHONPATH=. python docs/research/2026-12-m15-methods-aa/aa_student.py > \
        docs/research/2026-12-m15-methods-aa/aa_student.json
"""

from __future__ import annotations

import json

import numpy as np

from abkit.stats import create_method

ALPHA = 0.05
ITERATIONS = 40_000
CHUNK = 4_000
SEED = 20261213

#: (label, n_control, n_treatment, sd_control, sd_treatment, distribution).
#: The unequal-size, unequal-variance rows are the case Welch exists for: the
#: smaller arm carries the larger variance, which is where the pooled normal
#: reading under-covers most.
CELLS = [
    ("n=10/10 normal", 10, 10, 1.0, 1.0, "normal"),
    ("n=30/30 normal", 30, 30, 1.0, 1.0, "normal"),
    ("n=15/60 sd 3:1 normal", 15, 60, 3.0, 1.0, "normal"),
    ("n=100/100 normal", 100, 100, 1.0, 1.0, "normal"),
    ("n=30/30 lognormal", 30, 30, 1.0, 1.0, "lognormal"),
    ("n=200/200 lognormal", 200, 200, 1.0, 1.0, "lognormal"),
]


def _draw(rng, size, n, sd, dist):
    if dist == "lognormal":
        return sd * rng.lognormal(0.0, 1.0, (size, n))
    return rng.normal(0.0, sd, (size, n))


def _moments(x):
    n = np.full(x.shape[0], float(x.shape[1]))
    mean = x.mean(axis=1)
    m2 = ((x - mean[:, None]) ** 2).sum(axis=1)
    return {"n": n, "mean": mean, "m2": m2}


def run() -> dict:
    rng = np.random.default_rng(SEED)
    methods = {
        ref: create_method(
            "t-test", alpha=ALPHA, params={"test_type": "absolute", "reference": ref}
        )
        for ref in ("normal", "student")
    }
    out = []
    for label, n1, n2, sd1, sd2, dist in CELLS:
        hits = dict.fromkeys(methods, 0)
        below = dict.fromkeys(methods, 0)
        for start in range(0, ITERATIONS, CHUNK):
            size = min(CHUNK, ITERATIONS - start)
            arm_1 = _moments(_draw(rng, size, n1, sd1, dist))
            arm_2 = _moments(_draw(rng, size, n2, sd2, dist))
            # an exact null: equal population means in every cell (the 3:1 cell
            # differs in variance only — the Behrens–Fisher null Welch is for)
            for ref, method in methods.items():
                batch = method.from_suffstats_array(arm_1, arm_2)
                sig = (batch.left_bound > 0) | (batch.right_bound < 0)
                hits[ref] += int(sig.sum())
                below[ref] += int((sig & (batch.right_bound < 0)).sum())
        row = {"cell": label}
        for ref in methods:
            fpr = hits[ref] / ITERATIONS
            row[f"fpr_{ref}"] = round(fpr, 4)
            row[f"se_{ref}"] = round(float(np.sqrt(fpr * (1 - fpr) / ITERATIONS)), 4)
            row[f"negative_share_{ref}"] = round(below[ref] / hits[ref], 3) if hits[ref] else None
        out.append(row)
    return {"alpha": ALPHA, "iterations": ITERATIONS, "seed": SEED, "cells": out}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))

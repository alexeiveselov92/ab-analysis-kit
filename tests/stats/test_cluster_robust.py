"""m15 MTH-4 (D6) — ``ratio-delta`` IS the CR0 cluster-robust test.

A design randomized by cluster (a user with several sessions, a store with
several customers) is a ratio metric per cluster: numerator = the cluster's
summed outcome, denominator = its member count. Its difference of ratios is
the OLS coefficient of ``y ~ 1 + treated`` over the MEMBERS, and the delta-method
variance ``ratio-delta`` reports is that coefficient's CR0 sandwich variance with
the cluster as the cluster. Both references here work on the member-level data
the method never sees: a hand-written sandwich, and statsmodels' own clustered
covariance with its small-sample correction switched off.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
import statsmodels.api as sm
from scipy.special import ndtri

from abkit.stats import create_method
from abkit.stats.samples import RatioSample

ALPHA = 0.05


def _clustered_arm(rng, clusters, lift):
    """Members nested in clusters, with a shared cluster effect (correlated
    members — the case where a per-member test is wrong)."""
    sizes = rng.integers(1, 9, clusters)
    shared = rng.normal(0.0, 1.0, clusters)
    members = [shared[g] + lift + rng.normal(0.0, 1.0, size) for g, size in enumerate(sizes)]
    return members


def _member_data(control, treatment):
    y, treated, group = [], [], []
    for arm, (clusters, flag) in enumerate(((control, 0.0), (treatment, 1.0))):
        for g, values in enumerate(clusters):
            y.extend(values)
            treated.extend([flag] * len(values))
            group.extend([arm * 10_000 + g] * len(values))
    return np.array(y), np.array(treated), np.array(group)


def _sandwich_cr0(y, treated, group):
    x = np.column_stack([np.ones_like(y), treated])
    bread = np.linalg.inv(x.T @ x)
    beta = bread @ x.T @ y
    resid = y - x @ beta
    meat = np.zeros((2, 2))
    for g in np.unique(group):
        score = x[group == g].T @ resid[group == g]
        meat += np.outer(score, score)
    return beta[1], (bread @ meat @ bread)[1, 1]


def _ratio_arm(clusters, name):
    return RatioSample(
        np.array([values.sum() for values in clusters]),
        np.array([float(values.size) for values in clusters]),
        name=name,
    )


@pytest.mark.parametrize("seed", range(5))
def test_ratio_delta_variance_is_the_cr0_sandwich(seed):
    rng = np.random.default_rng(seed)
    control = _clustered_arm(rng, 60, 0.0)
    treatment = _clustered_arm(rng, 75, 0.3)
    result = create_method(
        "ratio-delta", alpha=ALPHA, params={"test_type": "absolute"}
    ).from_samples(_ratio_arm(control, "c"), _ratio_arm(treatment, "t"))
    half_width = (result.right_bound - result.left_bound) / 2.0
    variance = (half_width / ndtri(1.0 - ALPHA / 2.0)) ** 2

    y, treated, group = _member_data(control, treatment)
    coefficient, cr0 = _sandwich_cr0(y, treated, group)
    assert math.isclose(result.effect, coefficient, rel_tol=1e-9)
    assert math.isclose(variance, cr0, rel_tol=1e-9)

    fit = sm.OLS(y, sm.add_constant(treated)).fit(
        cov_type="cluster", cov_kwds={"groups": group, "use_correction": False}
    )
    assert math.isclose(variance, float(fit.cov_params()[1, 1]), rel_tol=1e-9)


def test_the_per_member_test_is_what_the_diagnosis_warns_about():
    """The naive member-level variance ignores the shared cluster effect, so it
    is SMALLER than CR0 — the direction that inflates false positives."""
    rng = np.random.default_rng(11)
    control = _clustered_arm(rng, 80, 0.0)
    treatment = _clustered_arm(rng, 80, 0.0)
    y, treated, group = _member_data(control, treatment)
    _, cr0 = _sandwich_cr0(y, treated, group)
    naive = sm.OLS(y, sm.add_constant(treated)).fit(cov_type="HC0").cov_params()[1, 1]
    assert naive < 0.6 * cr0

"""The always-valid confidence sequence — a closed-form widening of the fixed CI.

M5 decision D2 (docs/specs/m5-implementation-plan.md; docs/specs/statistics-changes.md
§4): the pure ``abkit.stats`` core exposes a per-look ``(effect, SE)`` sufficient
statistic, not the raw observation stream, so the always-valid interval is the
**asymptotic Gaussian confidence sequence** (Waudby-Smith & Ramdas 2021 — the
Robbins/Howard normal mixture applied to the estimate), NOT the exact finite-sample
Robbins/Howard mSPRT (which needs running sums). It is an experiment-level MODE
transform (D1) — never a method plugin, never a name special-case — that consumes
whatever ``(effect, SE)`` the bound method already produced and **never re-derives a
variance**.

The math. With ``V = SE^2`` and a fixed mixing variance ``tau^2`` (mixture.py), the
two-sided normal-mixture confidence sequence at a look is ``effect ± r`` where

    r = sqrt( (2 * V * (V + tau^2) / tau^2) * ( ln(1/alpha) + 0.5 * ln((V + tau^2)/V) ) ).

Derivation: the mixture likelihood ratio against a ``N(theta_0, tau^2)`` alternative,
``Lambda(theta_0) = sqrt(V/(V+tau^2)) * exp( tau^2 (effect - theta_0)^2 / (2 V (V+tau^2)) )``,
is a non-negative martingale under ``theta_0``; by Ville's inequality the set
``{ theta_0 : Lambda(theta_0) <= 1/alpha }`` covers the truth simultaneously at every
look with probability >= 1 - alpha. Inverting the inequality gives ``r`` above. The
always-valid p-value is the dual, ``min(1, 1/Lambda(0))``, so ``p <= alpha`` iff the
interval excludes zero (pinned by a test). The guarantee is finite-sample if the
estimate were exactly Gaussian and **asymptotic-anytime** otherwise (documented, never
over-claimed as exact mSPRT).

The always-valid interval always strictly contains the fixed-horizon interval (it is
wider by construction — the price of anytime validity), so an early WIN/LOSE read off
it is honest under optional stopping (the readout lifts its pre-horizon refusal only
for ``ci_kind='always_valid'``).

Purity (D5): plain primitives only.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
import scipy.special as special

from abkit.stats.base import BaseMethod
from abkit.stats.effects import FloatArray
from abkit.stats.exceptions import AsymmetricCIError


@lru_cache(maxsize=64)
def _half_width_z(alpha: float) -> float:
    """``ndtri(1 − alpha/2)`` — data-independent, cached per alpha (M7 WP1).

    Bit-identical to the ``sps.norm.ppf(1 − alpha/2)`` it replaces (scipy's
    ``norm._ppf`` IS ``ndtri``); only a handful of distinct alphas exist per
    process, while the A/A scoring loop calls :func:`se_from_ci_length` once
    per iteration per look.
    """
    return float(special.ndtri(1.0 - alpha / 2.0))


def require_symmetric_ci(method: BaseMethod, *, entry: str) -> None:
    """Refuse SE-by-CI-inversion for a method whose fixed CI is asymmetric (STAT-3a).

    The single gate behind every inversion entry. ``method`` must be a BOUND
    INSTANCE: :attr:`BaseMethod.asymmetric_ci` is instance-resolved on purpose (a
    param can switch the interval shape — m13 STAT-3's Miettinen–Nurminen), so a
    caller holding only the class would read the class default and sail through the
    very case the guard exists for. Handing a class in is a programming error, not
    a symmetric CI: it raises ``TypeError`` rather than answering.
    """
    if not isinstance(method, BaseMethod):
        if isinstance(method, type) and issubclass(method, BaseMethod):
            raise TypeError(
                f"{entry}: pass the BOUND method instance, not the class "
                f"{method.__name__!r} — asymmetric_ci is resolved per instance "
                "(a param may switch the interval shape)"
            )
        raise TypeError(f"{entry}: expected a BaseMethod instance, got {method!r}")
    if method.asymmetric_ci:
        shape = (
            "reads its interval off a Student-t quantile (reference: student)"
            if method.student_only_interval
            else "builds an asymmetric confidence interval"
        )
        raise AsymmetricCIError(
            f"{method.name}: {shape}, so {entry} cannot "
            "recover its standard error by inverting the CI width (that inversion assumes "
            "effect ± z·SE). The always-valid sequential mode is unavailable for this "
            "method — declare supports_sequential=False to leave its series fixed"
        )


def se_from_ci_length(ci_length: float, alpha: float, *, method: BaseMethod) -> float:
    """Recover the effect standard error by inverting a symmetric normal CI (D3).

    Every parametric method builds its fixed CI as
    ``effect ± norm.ppf(1 - alpha/2) * SE`` (``effects.normal_test``), so
    ``ci_length = 2 * norm.ppf(1 - alpha/2) * SE`` and therefore

        SE = ci_length / (2 * norm.ppf(1 - alpha/2)).

    This CI-inversion is the ONLY sanctioned SE recovery: it preserves the
    delta-method covariance already baked into ``ci_length`` (relative / CUPED /
    ratio-delta), is method-agnostic, and never re-derives the per-arm variances
    (which would drop the covariance term). Returns NaN for a NaN/degenerate CI
    (the fixed path's NaN-bound bucket — never an exception).

    ``method`` is the bound method that BUILT this interval, and it is required
    (STAT-3a): the symmetry premise above is the whole of the recovery, so no caller
    may invert a width without saying whose width it is. An asymmetric method raises
    :class:`~abkit.stats.exceptions.AsymmetricCIError` — see :func:`require_symmetric_ci`.
    """
    require_symmetric_ci(method, entry="se_from_ci_length")
    if not math.isfinite(ci_length) or ci_length < 0.0:
        return float("nan")
    return ci_length / (2.0 * _half_width_z(alpha))


def sequentialize(
    effect: float, se: float, tau2: float, alpha: float
) -> tuple[float, float, float]:
    """Return ``(lo, hi, av_pvalue)`` — the always-valid interval + p-value at a look.

    ``se`` is the effect standard error (recover it from a fixed CI via
    :func:`se_from_ci_length`); ``tau2`` is the fixed mixture variance from
    :func:`abkit.stats.sequential.mixture.mixture_tau2`. A degenerate look
    (non-finite ``effect``/``se`` or ``se <= 0``) returns ``(nan, nan, nan)`` — it
    is tallied in the NaN-bound bucket, never a silent non-rejection and never an
    exception. Programming-contract violations (``alpha`` out of range, non-positive
    ``tau2``) raise ``ValueError``.

    Deliberately NOT guarded by :func:`require_symmetric_ci` (STAT-3a): this function
    is GIVEN a standard error, it never infers one, and the symmetry premise belongs
    to the inference. ``abk plan`` calls it with a variance it computed itself. Every
    other caller obtains ``se`` from :func:`se_from_ci_length`, which has already
    refused. (Constructing a score interval's sequence needs the critical value INSIDE
    the root-find — plan §6a item 2 — not this widening.)
    """
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha must be in (0, 1), got {alpha!r}")
    if not math.isfinite(tau2) or tau2 <= 0.0:
        raise ValueError(f"tau2 (mixture variance) must be finite and positive, got {tau2!r}")
    if not (math.isfinite(effect) and math.isfinite(se)) or se <= 0.0:
        nan = float("nan")
        return (nan, nan, nan)

    var = se * se
    ln_inv_alpha = -math.log(alpha)
    denom = 2.0 * var * (var + tau2)  # 2 V (V + tau^2), shared by radius and p-value
    ratio = (var + tau2) / var
    radius = math.sqrt((denom / tau2) * (ln_inv_alpha + 0.5 * math.log(ratio)))
    lo = effect - radius
    hi = effect + radius

    # Always-valid p-value = min(1, 1/Lambda(0)); p <= alpha iff 0 is excluded.
    inv_lambda = math.sqrt(ratio) * math.exp(-(tau2 * effect * effect) / denom)
    pvalue = inv_lambda if inv_lambda < 1.0 else 1.0
    return (lo, hi, pvalue)


# --- the array-wise siblings (M7 WP2) ---------------------------------------------
#
# Strictly additive: the SAME closed-form math as the scalar functions above,
# evaluated with numpy broadcasting for the validate hot path (one row per
# iteration/look). ``tau2``/``alpha`` stay scalar — frozen once per cell by
# ``_cell_tau2``, exactly like the scalar loop. Parity is pinned row-by-row by
# ``tests/stats/sequential/test_sequential_arrays.py``.


def se_from_ci_length_array(
    ci_length: FloatArray, alpha: float, *, method: BaseMethod
) -> FloatArray:
    """Array-wise :func:`se_from_ci_length`: per-row SE by CI-inversion (D3).

    NaN/negative ``ci_length`` rows → NaN (the scalar NaN-bound bucket), as a
    mask instead of the scalar early return. ``method`` is required and refused
    identically — the batch engine is the A/A instrument's hot path, i.e. exactly
    where a silent mis-recovery would be certified as calibrated (STAT-3a).
    """
    require_symmetric_ci(method, entry="se_from_ci_length_array")
    ci_length = np.asarray(ci_length, dtype=np.float64)
    with np.errstate(invalid="ignore"):
        se = ci_length / (2.0 * _half_width_z(alpha))
        return np.where(~np.isfinite(ci_length) | (ci_length < 0.0), np.nan, se)


def sequentialize_array(
    effect: FloatArray, se: FloatArray, tau2: float, alpha: float
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Array-wise :func:`sequentialize`: per-row ``(lo, hi, av_pvalue)``.

    Same contract: programming errors (``alpha`` out of range, non-positive
    ``tau2`` — both scalar) raise ``ValueError``; a degenerate ROW (non-finite
    ``effect``/``se`` or ``se <= 0``) is a NaN triple, never an exception.
    """
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha must be in (0, 1), got {alpha!r}")
    if not math.isfinite(tau2) or tau2 <= 0.0:
        raise ValueError(f"tau2 (mixture variance) must be finite and positive, got {tau2!r}")
    effect = np.asarray(effect, dtype=np.float64)
    se = np.asarray(se, dtype=np.float64)

    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        degenerate = ~np.isfinite(effect) | ~np.isfinite(se) | (se <= 0.0)
        # NaN-poison the SE: NaN propagates through radius/p-value exactly like
        # the scalar early return, and np.where(inv_lambda < 1.0, …, 1.0) on a
        # NaN row is masked away below before it could echo the scalar's
        # else-branch 1.0.
        se = np.where(degenerate, np.nan, se)

        var = se * se
        ln_inv_alpha = -math.log(alpha)
        denom = 2.0 * var * (var + tau2)  # 2 V (V + tau^2), shared by radius and p-value
        ratio = (var + tau2) / var
        radius = np.sqrt((denom / tau2) * (ln_inv_alpha + 0.5 * np.log(ratio)))
        lo = effect - radius
        hi = effect + radius

        # Always-valid p-value = min(1, 1/Lambda(0)); p <= alpha iff 0 is excluded.
        inv_lambda = np.sqrt(ratio) * np.exp(-(tau2 * effect * effect) / denom)
        pvalue = np.where(degenerate, np.nan, np.where(inv_lambda < 1.0, inv_lambda, 1.0))
    return (lo, hi, pvalue)

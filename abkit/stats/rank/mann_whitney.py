"""``mann-whitney`` — Cliff's δ with the unconditional rank variance (m15 MTH-2, D4).

The question a rank test answers is "does a treatment unit tend to sit above a
control unit?", not "did the mean move?" — the right question for an outcome
whose mean is carried by a few whales. The estimand is Cliff's δ::

    δ = P(T > C) − P(T < C)   ∈ [−1, 1],   0 under H0: P(T > C) = P(T < C)

(ties count half on each side), i.e. ``2·AUC − 1``. It is invariant to any
monotone transform of the metric, so the long tail cannot drive it.

**Variance — the unconditional one, and that is the design decision.** The
textbook Mann–Whitney p-value uses the PERMUTATION variance, which is exact
under ``F_T = F_C`` and wrong everywhere else — including the null this method
is meant to test (equal medians/stochastic equality with unequal spreads), and
every non-null point an interval has to cover. The DeLong / Brunner–Munzel
variance is consistent off the null too::

    Var(AUC) = S_T / n_T + S_C / n_C

where ``S_T`` is the (n−1) variance, over the treatment units, of each unit's
placement — the share of control units below it — and ``S_C`` the mirror. Both
placements come from mid-ranks in O(N log N): a unit's pooled rank minus its
rank within its own arm is the number of other-arm units below it (ties half).

**One statistic for both outputs, read off a t.** The interval is
``δ ± t·SE`` and the p-value is the two-sided tail of ``δ/SE`` — the same
statistic, so ``0 ∉ CI ⟺ p < α`` holds by construction, which a permutation
p-value beside a Wald interval would not give. The reference is Brunner and
Munzel's: Student-t with Welch–Satterthwaite degrees of freedom over the two
placement variances (scipy's ``brunnermunzel`` default). The normal reading
over-rejects at small arms — 6.2% at 20/20 against a nominal 5%, measured in
``docs/research/2026-12-m15-methods-aa/`` — and a new method owes no series a
legacy default. The interval is NOT clipped to [−1, 1]: a clipped interval is
no longer ``effect ± t·SE``, and the bound past ±1 only appears where the arms
barely overlap (read it as "at least").

Sample-only (``requires_samples``): ranks need the units, so there is no
``from_suffstats`` — the pipeline always hands it per-unit samples; the
planner, the STATE writer and explore's Tier E read the capability and route
around it.
"""

from __future__ import annotations

import numpy as np
from scipy.stats import rankdata

from abkit.stats.base import BaseMethod, ParamSpec, require_pair_type
from abkit.stats.effects import EffectEstimate, normal_test, welch_df
from abkit.stats.exceptions import SampleValidationError
from abkit.stats.registry import register
from abkit.stats.result import TestResult
from abkit.stats.samples import Sample

#: δ has no relative form (a "lift" of a probability difference over nothing),
#: so the method declares the absolute scale — and only it — explicitly: every
#: surface that formats an effect reads ``test_type`` to decide ``+6.2%`` vs
#: ``0.062``.
ABSOLUTE_ONLY_PARAM = ParamSpec(
    name="test_type",
    types=(str,),
    default="absolute",
    choices=("absolute",),
    description="Cliff's δ is a difference of probabilities: absolute only.",
)

SMALL_ARM_WARNING = (
    "mann-whitney needs at least two units an arm for the rank variance; "
    "returning NaN test outputs"
)
NO_OVERLAP_WARNING = (
    "the rank variance is zero — the arms do not overlap at all, or every value "
    "is tied; δ is reported without an interval or p-value"
)


def placements(values_1: np.ndarray, values_2: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each unit's placement in the OTHER arm, from mid-ranks (ties half).

    Returns ``(p_1, p_2)``: ``p_2[j]`` is the share of arm-1 units below arm-2
    unit ``j``; ``p_1[i]`` the share of arm-2 units below arm-1 unit ``i``.
    """
    n_1, n_2 = values_1.size, values_2.size
    pooled = rankdata(np.concatenate([values_1, values_2]))
    p_1 = (pooled[:n_1] - rankdata(values_1)) / n_2
    p_2 = (pooled[n_1:] - rankdata(values_2)) / n_1
    return p_1, p_2


def cliffs_delta(values_1: np.ndarray, values_2: np.ndarray) -> tuple[EffectEstimate, float | None]:
    """δ = 2·AUC − 1 with the unconditional (DeLong / Brunner–Munzel) variance,
    and the Welch–Satterthwaite df of that variance (``None`` when it is not a
    positive number — the variance gate then names the reason)."""
    n_1, n_2 = values_1.size, values_2.size
    if n_1 < 2 or n_2 < 2:
        delta = float("nan")
        if n_1 and n_2:
            delta = float(2.0 * placements(values_1, values_2)[1].mean() - 1.0)
        return EffectEstimate(effect=delta, var=float("nan"), warnings=[SMALL_ARM_WARNING]), None
    p_1, p_2 = placements(values_1, values_2)
    auc = float(p_2.mean())
    # S_C is the variance of P(T > c_i) = 1 − p_1[i]; a reflection keeps the variance.
    var_mean_2 = float(np.var(p_2, ddof=1) / n_2)
    var_mean_1 = float(np.var(p_1, ddof=1) / n_1)
    var_auc = var_mean_1 + var_mean_2
    if var_auc == 0.0:
        return EffectEstimate(effect=2.0 * auc - 1.0, var=0.0, warnings=[NO_OVERLAP_WARNING]), None
    df = float(welch_df(var_mean_1, n_1, var_mean_2, n_2))
    return EffectEstimate(effect=2.0 * auc - 1.0, var=4.0 * var_auc), df


@register(aliases=("mannwhitney", "mann-whitney-u"))
class MannWhitney(BaseMethod):
    """Cliff's δ (treatment over control) with a coherent Brunner–Munzel interval and p-value."""

    name = "mann-whitney"
    param_specs = (ABSOLUTE_ONLY_PARAM,)
    requires_samples = True
    # A normal-quantile interval on δ would invert, but the A/A engine scores
    # through suffstats, so the always-valid column could never be calibrated;
    # the sample-only methods are fixed-horizon (the bootstrap precedent).
    supports_sequential = False

    def from_samples(self, sample_1: Sample, sample_2: Sample) -> TestResult:
        require_pair_type(self.name, sample_1, sample_2, Sample)
        estimate, df = cliffs_delta(sample_1.array, sample_2.array)
        test = normal_test(estimate, self.alpha, df=df)
        return self._result_from_normal_test(
            test,
            name_1=sample_1.name,
            name_2=sample_2.name,
            value_1=sample_1.mean,
            value_2=sample_2.mean,
            std_1=sample_1.std,
            std_2=sample_2.std,
            size_1=sample_1.sample_size,
            size_2=sample_2.sample_size,
        )

    def from_suffstats(self, stats_1: object, stats_2: object) -> TestResult:
        raise SampleValidationError(
            f"{self.name}: a rank method needs per-unit samples — sufficient "
            "statistics carry no ranks"
        )

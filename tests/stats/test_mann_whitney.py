"""m15 MTH-2 — ``mann-whitney`` (Cliff's δ) and the ``requires_samples`` capability.

The known answers come from OUTSIDE the method: δ from a brute-force pair count,
the statistic and p-value from scipy's ``brunnermunzel`` (the same unconditional
variance, an independent implementation).
"""

from __future__ import annotations

import ast
import math
from pathlib import Path

import numpy as np
import pytest
from scipy import stats as sps

from abkit.stats import Sample, available_methods, create_method, get_method_class
from abkit.stats.exceptions import MethodParamError, SampleValidationError
from abkit.stats.rank.mann_whitney import NO_OVERLAP_WARNING, SMALL_ARM_WARNING, cliffs_delta

pytestmark = pytest.mark.unit

ALPHA = 0.05
ROOT = Path(__file__).resolve().parents[2]


def _mw(control, treatment, alpha=ALPHA):
    return create_method("mann-whitney", alpha=alpha).from_samples(
        Sample(np.asarray(control, dtype=float), name="control"),
        Sample(np.asarray(treatment, dtype=float), name="treatment"),
    )


def _brute_delta(control, treatment) -> float:
    c, t = np.asarray(control, float), np.asarray(treatment, float)
    return float((t[:, None] > c[None, :]).mean() - (t[:, None] < c[None, :]).mean())


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("rounding", [None, 0])  # 0 decimals ⇒ heavy ties
def test_delta_and_p_match_brute_force_and_brunner_munzel(seed, rounding) -> None:
    rng = np.random.default_rng(seed)
    control = rng.lognormal(0.0, 1.0, 60)
    treatment = rng.lognormal(0.2, 1.4, 85)
    if rounding is not None:
        control, treatment = np.round(control, rounding), np.round(treatment, rounding)
    result = _mw(control, treatment)

    assert math.isclose(result.effect, _brute_delta(control, treatment), abs_tol=1e-12)
    reference = sps.brunnermunzel(control, treatment)  # the t reference, scipy's default
    estimate, df = cliffs_delta(control, treatment)
    # brunnermunzel(x, y) is positive when y sits above x — δ's orientation
    critical = sps.t.ppf(1 - ALPHA / 2, df)
    se = (result.right_bound - result.left_bound) / (2 * critical)
    assert math.isclose(result.effect / se, reference.statistic, rel_tol=1e-10)
    assert math.isclose(result.pvalue, reference.pvalue, rel_tol=1e-10)


def test_the_interval_and_the_p_value_are_one_decision() -> None:
    """``0 ∉ CI ⟺ p < α`` on every draw — one Wald statistic behind both."""
    rng = np.random.default_rng(7)
    decided = 0
    for _ in range(400):
        control = rng.exponential(1.0, 30)
        treatment = rng.exponential(1.0 + rng.uniform(0, 0.8), 30)
        result = _mw(control, treatment)
        excludes = result.left_bound > 0 or result.right_bound < 0
        assert excludes == (result.pvalue < ALPHA) == result.reject
        decided += excludes
    assert 0 < decided < 400, "the sweep must contain both decisions"


def test_a_monotone_transform_moves_nothing() -> None:
    """The point of a rank method: a log, a cube or a cap on the top cannot move δ."""
    rng = np.random.default_rng(11)
    control, treatment = rng.lognormal(0, 2, 50), rng.lognormal(0.4, 2, 70)
    raw = _mw(control, treatment)
    for transform in (np.log, np.cbrt, lambda x: 5.0 * x + 3.0):
        moved = _mw(transform(control), transform(treatment))
        assert moved.effect == raw.effect
        assert moved.pvalue == raw.pvalue


def test_one_whale_moves_the_mean_and_not_delta() -> None:
    rng = np.random.default_rng(5)
    control, treatment = rng.exponential(1, 200), rng.exponential(1, 200)
    top = int(np.argmax(treatment))
    treatment[top] = control.max() + 1.0  # already above every control unit
    base = _mw(control, treatment)
    whale = treatment.copy()
    whale[top] = 1e6  # the same rank, a thousand-fold the value
    with_whale = _mw(control, whale)
    assert with_whale.value_2 > 100 * base.value_2  # the mean is wrecked
    assert with_whale.effect == base.effect  # the ranks are not


def test_degenerate_arms_report_nan_with_their_own_reason() -> None:
    small = _mw([1.0], [2.0, 3.0, 4.0])
    assert small.effect == 1.0 and math.isnan(small.pvalue)
    assert SMALL_ARM_WARNING in small.warnings

    separated = _mw([1.0, 2.0, 3.0], [4.0, 5.0, 6.0])
    assert separated.effect == 1.0
    assert math.isnan(separated.pvalue) and math.isnan(separated.left_bound)
    assert NO_OVERLAP_WARNING in separated.warnings

    tied = _mw([2.0, 2.0, 2.0], [2.0, 2.0])
    assert tied.effect == 0.0 and NO_OVERLAP_WARNING in tied.warnings


def test_suffstats_are_refused_and_relative_is_not_a_choice() -> None:
    method = create_method("mann-whitney", alpha=ALPHA)
    with pytest.raises(SampleValidationError, match="per-unit samples"):
        method.from_suffstats(object(), object())
    assert method.test_type == "absolute"
    with pytest.raises(MethodParamError):
        create_method("mann-whitney", alpha=ALPHA, params={"test_type": "relative"})
    # the default declares nothing, so the identity is the bare name
    assert method.method_config_id == create_method("mannwhitney").method_config_id


# --- the requires_samples capability (m15 D3) -----------------------------------------


def test_the_sample_only_roster_is_declared_not_inferred_from_a_seed() -> None:
    """Every seeded method is sample-only; the converse is no longer true."""
    sample_only = {n for n in available_methods() if get_method_class(n).requires_samples}
    seeded = {
        n
        for n in available_methods()
        if any(spec.name == "seed" for spec in get_method_class(n).param_specs)
    }
    assert seeded < sample_only
    assert sample_only - seeded == {"mann-whitney"}


#: Where asking "does it declare a seed" is still the RIGHT question: deriving a
#: per-row seed, or choosing the word "resampling" for a refusal already decided by
#: ``requires_samples``. Anything else asking it means "needs samples" — the proxy
#: D3 retired, which a seedless rank method would fall through.
SEED_PROBE_ALLOWED = {
    ("abkit/tuning/recompute.py", "_needs_seed"),
    ("abkit/pipeline/analyze.py", "compare_pairs"),
    # which KIND of sample-only method (resampling vs rank), asked after requires_samples
    ("abkit/planning/plan.py", "is_resampling"),
    ("abkit/planning/draft.py", "_rank_one"),
}


def _seed_probes(source: str) -> set[str]:
    """Functions containing ``<x>.name == "seed"`` — the seed-as-capability probe."""
    found: set[str] = set()
    tree = ast.parse(source)
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for node in ast.walk(func):
            if (
                isinstance(node, ast.Compare)
                and isinstance(node.left, ast.Attribute)
                and node.left.attr == "name"
                and any(isinstance(c, ast.Constant) and c.value == "seed" for c in node.comparators)
            ):
                found.add(func.name)
    return found


def test_no_module_asks_the_seed_question_to_mean_the_samples_question() -> None:
    probes = {
        (str(path.relative_to(ROOT)), name)
        for path in (ROOT / "abkit").rglob("*.py")
        if not path.is_relative_to(ROOT / "abkit" / "stats")
        for name in _seed_probes(path.read_text())
    }
    # nested helpers report under their own name; collapse to the enclosing allowlist
    unexpected = {probe for probe in probes if probe not in SEED_PROBE_ALLOWED}
    assert not unexpected, (
        f"{sorted(unexpected)} decide something by 'declares a seed' — if the question "
        "is 'can moments serve it', read requires_samples; if it really is about the "
        "seed, add it to SEED_PROBE_ALLOWED with the reason"
    )
    assert SEED_PROBE_ALLOWED <= probes, "an allowlisted probe is gone — prune the list"


def test_the_gate_bites_on_the_retired_proxy() -> None:
    hostile = (
        "def tier(cls):\n"
        "    if any(spec.name == 'seed' for spec in cls.param_specs):\n"
        "        return 'S'\n"
    )
    assert _seed_probes(hostile) == {"tier"}


def test_every_consumer_routes_a_rank_method_around_the_moments() -> None:
    from abkit.pipeline.state import _sample_only
    from abkit.planning.plan import sample_only_refusal
    from abkit.tuning.recompute import alpha_knob_tier, classify_knob

    rank = get_method_class("mann-whitney")
    assert _sample_only("mann-whitney") and not _sample_only("t-test")
    assert sample_only_refusal(rank) == "rank method — no versioned power formula"
    assert sample_only_refusal(get_method_class("bootstrap")).startswith("resampling method")
    assert classify_knob(rank, "test_type") == "S" and alpha_knob_tier(rank) == "S"

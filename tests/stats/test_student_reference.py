"""``reference: student`` (m15 MTH-1) — known answers against an independent reference.

The reference is scipy's own Welch and paired t-tests (``ttest_ind(equal_var=False)``,
``ttest_rel``), which share nothing with abkit's moment path: they read raw samples,
not ``SufficientStats``. Where scipy has no counterpart (CUPED, the ratio), the
expectation is the textbook formula written out here from the moments, on the same
data, and pinned at rel-1e-9.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pytest
import scipy.stats as sps

from abkit.stats import create_method
from abkit.stats.effects import STUDENT_DF_WARNING, LazyStudent
from abkit.stats.exceptions import AbkitStatsWarning
from abkit.stats.samples import RatioSample, Sample

ALPHA = 0.05
FIVE = ("t-test", "cuped-t-test", "paired-t-test", "paired-cuped-t-test", "ratio-delta")


def _student(name: str, **params: object):
    return create_method(name, alpha=ALPHA, params={"reference": "student", **params})


@pytest.fixture
def small_arms() -> tuple[np.ndarray, np.ndarray]:
    """Unequal sizes and variances — the case Welch's df exists for."""
    rng = np.random.default_rng(15)
    return rng.normal(10.0, 3.0, 25), rng.normal(11.5, 5.0, 40)


def test_ttest_absolute_is_scipys_welch_test(small_arms) -> None:
    control, treatment = small_arms
    result = _student("t-test", test_type="absolute").compare_pair(
        Sample(control, name="c"), Sample(treatment, name="t")
    )
    reference = sps.ttest_ind(treatment, control, equal_var=False)
    interval = reference.confidence_interval(1 - ALPHA)
    assert result.pvalue == pytest.approx(reference.pvalue, rel=1e-12)
    assert result.left_bound == pytest.approx(interval.low, rel=1e-12)
    assert result.right_bound == pytest.approx(interval.high, rel=1e-12)
    assert result.effect == pytest.approx(treatment.mean() - control.mean(), rel=1e-12)


def test_paired_ttest_absolute_is_scipys_paired_test(small_arms) -> None:
    control = small_arms[0]
    treatment = control + np.random.default_rng(3).normal(0.6, 1.5, control.size)
    result = _student("paired-t-test", test_type="absolute").compare_pair(
        Sample(control, name="c"), Sample(treatment, name="t")
    )
    reference = sps.ttest_rel(treatment, control)
    interval = reference.confidence_interval(1 - ALPHA)
    assert result.pvalue == pytest.approx(reference.pvalue, rel=1e-12)
    assert result.left_bound == pytest.approx(interval.low, rel=1e-12)
    assert result.right_bound == pytest.approx(interval.high, rel=1e-12)


def test_ratio_delta_is_welch_on_the_unbiased_linearisation() -> None:
    """The linearised per-unit residual ``(num − R·den)/den̄`` with an (n−1) variance,
    then Welch — written out from raw arrays, not from the method's moments."""
    rng = np.random.default_rng(7)
    arms = []
    for size, rate in ((30, 0.30), (45, 0.36)):
        den = rng.integers(1, 6, size).astype(float)
        num = rng.binomial(den.astype(int), rate).astype(float)
        arms.append((num, den))
    result = _student("ratio-delta", test_type="absolute").compare_pair(
        RatioSample(*arms[0], name="c"), RatioSample(*arms[1], name="t")
    )

    ratios, var_means, sizes = [], [], []
    for num, den in arms:
        ratio = num.sum() / den.sum()
        residual = (num - ratio * den) / den.mean()
        ratios.append(ratio)
        var_means.append(residual.var(ddof=1) / num.size)
        sizes.append(num.size)
    se = math.sqrt(var_means[0] + var_means[1])
    df = (var_means[0] + var_means[1]) ** 2 / (
        var_means[0] ** 2 / (sizes[0] - 1) + var_means[1] ** 2 / (sizes[1] - 1)
    )
    effect = ratios[1] - ratios[0]
    critical = sps.t.ppf(1 - ALPHA / 2, df)
    assert result.left_bound == pytest.approx(effect - critical * se, rel=1e-9)
    assert result.right_bound == pytest.approx(effect + critical * se, rel=1e-9)
    assert result.pvalue == pytest.approx(2 * sps.t.sf(abs(effect) / se, df), rel=1e-9)


def test_cuped_reads_its_own_residual_variance_unbiased(small_arms) -> None:
    """θ untouched; the CUPED residual's variance takes (n−1), and Welch reads it."""
    rng = np.random.default_rng(11)
    control, treatment = small_arms
    cov_c = control * 0.8 + rng.normal(0, 1, control.size)
    cov_t = treatment * 0.8 + rng.normal(0, 1, treatment.size)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", AbkitStatsWarning)
        normal = create_method("cuped-t-test", alpha=ALPHA, params={"test_type": "absolute"})
        student = _student("cuped-t-test", test_type="absolute")
        arms = (
            Sample(control, cov_array=cov_c, name="c"),
            Sample(treatment, cov_array=cov_t, name="t"),
        )
        base, result = normal.compare_pair(*arms), student.compare_pair(*arms)
    theta = base.diagnostics["theta"]
    assert result.diagnostics["theta"] == theta  # the estimator is not the option
    assert result.effect == base.effect

    var_means = [
        (y - theta * x).var(ddof=1) / y.size for y, x in ((control, cov_c), (treatment, cov_t))
    ]
    se = math.sqrt(sum(var_means))
    df = sum(var_means) ** 2 / sum(
        v**2 / (y.size - 1) for v, y in zip(var_means, (control, treatment), strict=True)
    )
    critical = sps.t.ppf(1 - ALPHA / 2, df)
    assert result.right_bound - result.left_bound == pytest.approx(2 * critical * se, rel=1e-9)


@pytest.mark.parametrize("name", FIVE)
def test_student_is_wider_than_normal_and_converges_to_it(name: str) -> None:
    """Wider at 20 units an arm, equal to the normal to the 4th digit at 200 000."""
    for size, check in ((20, "wider"), (200_000, "limit")):
        arms = _arms(name, size)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", AbkitStatsWarning)
            normal = create_method(name, alpha=ALPHA, params={"test_type": "absolute"})
            base = normal.compare_pair(*arms)
            result = _student(name, test_type="absolute").compare_pair(*arms)
        if check == "wider":
            assert result.ci_length > base.ci_length
            assert result.pvalue > base.pvalue
        else:
            assert result.ci_length == pytest.approx(base.ci_length, rel=1e-4)


def _arms(name: str, size: int) -> tuple[object, object]:
    rng = np.random.default_rng(size)
    if name == "ratio-delta":
        den = [rng.integers(1, 6, size).astype(float) for _ in range(2)]
        return (
            RatioSample(rng.binomial(den[0].astype(int), 0.3).astype(float), den[0], name="c"),
            RatioSample(rng.binomial(den[1].astype(int), 0.33).astype(float), den[1], name="t"),
        )
    control = rng.normal(10.0, 3.0, size)
    treatment = (
        control + rng.normal(0.4, 2.0, size) if "paired" in name else rng.normal(10.4, 3.0, size)
    )
    if "cuped" in name:
        return (
            Sample(control, cov_array=control + rng.normal(0, 1, size), name="c"),
            Sample(treatment, cov_array=treatment + rng.normal(0, 1, size), name="t"),
        )
    return Sample(control, name="c"), Sample(treatment, name="t")


def test_fieller_under_student_is_coherent_with_the_absolute_student_p(small_arms) -> None:
    """Fieller's p-value IS the absolute test's (STAT-4) — that stays an equality with t."""
    arms = Sample(small_arms[0], name="c"), Sample(small_arms[1], name="t")
    absolute = _student("t-test", test_type="absolute").compare_pair(*arms)
    fieller = _student("t-test", interval="fieller").compare_pair(*arms)
    assert fieller.pvalue == absolute.pvalue
    assert (fieller.left_bound > 0 or fieller.right_bound < 0) == (fieller.pvalue < ALPHA)


def test_effect_distribution_is_the_t_the_interval_is_read_from(small_arms) -> None:
    result = _student("t-test", test_type="absolute").compare_pair(
        Sample(small_arms[0], name="c"), Sample(small_arms[1], name="t")
    )
    assert isinstance(result.effect_distribution, LazyStudent)
    low, high = result.effect_distribution.ppf([ALPHA / 2, 1 - ALPHA / 2])
    assert low == pytest.approx(result.left_bound, rel=1e-12)
    assert high == pytest.approx(result.right_bound, rel=1e-12)


@pytest.mark.parametrize("test_type", ["absolute", "relative"])
def test_a_one_unit_arm_has_no_degrees_of_freedom(test_type: str) -> None:
    """NaN with its own sentence — never a ZeroDivisionError, never a 'non-finite
    variance' message that sends the reader to their data."""
    result = _student("t-test", test_type=test_type).compare_pair(
        Sample(np.array([4.0]), name="c"), Sample(np.array([5.0, 6.0, 7.0]), name="t")
    )
    assert math.isnan(result.pvalue) and math.isnan(result.left_bound)
    assert STUDENT_DF_WARNING in result.warnings


def test_the_default_is_untouched_and_the_option_is_a_new_identity() -> None:
    default = create_method("t-test", alpha=ALPHA)
    explicit = create_method("t-test", alpha=ALPHA, params={"reference": "normal"})
    student = _student("t-test")
    assert default.method_config_id == explicit.method_config_id
    assert default.identity_params == {}
    assert student.identity_params == {"reference": "student"}
    assert student.method_config_id != default.method_config_id
    assert not default.asymmetric_ci and student.asymmetric_ci


def test_only_the_five_mean_methods_adopt_it() -> None:
    from abkit.stats.registry import available_methods, get_method_class

    adopters = {
        name
        for name in available_methods()
        if any(spec.name == "reference" for spec in get_method_class(name).param_specs)
    }
    assert adopters == set(FIVE)


# --- the refusals name the Student-t reference, not an "asymmetric" interval -----------


def test_every_refusal_names_the_reference_and_keeps_the_old_wording_otherwise() -> None:
    """A t interval is SYMMETRIC; calling it asymmetric sends the reader looking for a
    skew that is not there. Fieller beside student is still asymmetric, and keeps the
    STAT-3/STAT-4 sentence byte for byte (the plan golden pins it)."""
    from abkit.config.validator import asymmetric_interval_conflict
    from abkit.stats.exceptions import AsymmetricCIError
    from abkit.stats.sequential import se_from_ci_length
    from abkit.validate.scoring import _sequential_skip_note

    student = _student("t-test", test_type="absolute")
    both = _student("t-test", interval="fieller")
    fieller = create_method("t-test", alpha=ALPHA, params={"interval": "fieller"})
    assert student.student_only_interval
    assert not both.student_only_interval and not fieller.student_only_interval

    assert "reference: normal" in asymmetric_interval_conflict(student, sequential_enabled=True)
    assert "asymmetric" not in asymmetric_interval_conflict(student, sequential_enabled=True)
    assert "asymmetric confidence interval" in asymmetric_interval_conflict(
        both, sequential_enabled=True
    )
    assert asymmetric_interval_conflict(student, sequential_enabled=False) is None

    with pytest.raises(AsymmetricCIError, match="Student-t quantile"):
        se_from_ci_length(0.4, ALPHA, method=student)
    with pytest.raises(AsymmetricCIError, match="asymmetric confidence interval"):
        se_from_ci_length(0.4, ALPHA, method=both)

    assert "Student-t interval" in _sequential_skip_note(student)
    assert "asymmetric interval" in _sequential_skip_note(both)


@pytest.mark.parametrize(
    ("method", "params", "control", "treatment", "expected"),
    [
        (
            "t-test",
            {"test_type": "absolute"},
            [3.0, 3.0, 3.0],
            [3.0, 3.0, 3.0, 3.0],
            "effect variance is zero",
        ),
        (
            "t-test",
            {"test_type": "relative", "interval": "fieller"},
            [3.0, 3.0, 3.0],
            [4.0, 4.0, 4.0, 4.0],
            "relative interval undefined",
        ),
    ],
)
def test_undefined_variances_keep_their_own_sentence(method, params, control, treatment, expected):
    """A NaN df that comes from undefined VARIANCES is not "an arm has fewer than
    two units" (the m15 review's finding): both arms here have three or more, and
    the student reading must name the same cause the normal one does."""
    normal = create_method(method, params=params).from_samples(
        Sample(control, name="control"), Sample(treatment, name="treatment")
    )
    student = create_method(method, params={**params, "reference": "student"}).from_samples(
        Sample(control, name="control"), Sample(treatment, name="treatment")
    )
    assert any(expected in w for w in normal.warnings)
    assert any(expected in w for w in student.warnings), student.warnings
    assert STUDENT_DF_WARNING not in student.warnings
    assert math.isnan(student.pvalue)


def test_a_single_unit_arm_still_says_so():
    method = create_method("t-test", params={"test_type": "absolute", "reference": "student"})
    result = method.from_samples(Sample([1.0], name="c"), Sample([1.0, 2.0, 4.0], name="t"))
    assert STUDENT_DF_WARNING in result.warnings

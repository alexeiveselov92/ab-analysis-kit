"""The analyze stage: loaded role arrays → stats-core containers → TestResults.

Pure orchestration over ``abkit.stats`` — no DB, no SQL. Dispatch is
declarative (plan R8): ``method.input_kind`` selects the container family,
``is_paired`` gates unsupported designs, and the presence of a ``seed`` param
spec marks resampling methods that need the deterministic per-row seed
(``seed`` is identity-excluded, so injecting it never changes
``method_config_id``; re-runs are byte-stable).

Small-sample demotion (cumulative-intervals §6.1.4): below
``min_units_per_arm`` the pair is still recorded — counts and SRM stay
visible — but inference is withheld (``result=None`` → the enrich stage
writes NULLed test columns with ``insufficient_data=1``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np

from abkit.config.experiment_config import ComparisonConfig, ExperimentConfig
from abkit.config.metric_config import MetricConfig
from abkit.config.project_config import ProjectConfig
from abkit.loaders.metric_loader import MetricLoadResult
from abkit.stats import (
    AbkitStatsWarning,
    Fraction,
    RatioSample,
    Sample,
    TestResult,
    TwoTierAlphas,
    create_method,
    derive_seed,
    get_method_class,
    two_tier_alphas,
)
from abkit.stats.sequential import to_always_valid
from abkit.utils.warn_scope import capture_warnings


class AnalyzeError(Exception):
    """Raised when a comparison cannot be computed from the loaded data."""


@dataclass
class PairOutcome:
    """One variant pair at one cutoff: a TestResult or a demoted placeholder."""

    name_1: str
    name_2: str
    size_1: int
    size_2: int
    result: TestResult | None  # None => insufficient_data demotion
    warnings: list[str]


def effective_guardrail_correction(experiment: ExperimentConfig, project: ProjectConfig) -> str:
    """The guardrail tier's declaration, resolved experiment → project.

    Shared by the alphas below and the ``_ab_experiments`` column (m18 RO-3),
    so BI cannot read a policy the run did not apply. The read-time family
    (``readout._untiered_metrics``) resolves the same way, and also takes a
    missing project (a notebook call).
    """
    if experiment.guardrail_correction is not None:
        return experiment.guardrail_correction
    return project.statistics.guardrail_correction


def effective_secondary_correction(experiment: ExperimentConfig, project: ProjectConfig) -> str:
    """The OTHER metrics' declaration (neither main nor guardrail), experiment → project.

    The mirror of ``effective_guardrail_correction``: the alphas below, the
    ``_ab_experiments`` column and ``readout._untiered_metrics`` all resolve it
    this one way.
    """
    if experiment.secondary_correction is not None:
        return experiment.secondary_correction
    return project.statistics.secondary_correction


def is_other(comparison: ComparisonConfig) -> bool:
    """Neither the main metric nor a guardrail — what ``secondary_correction`` governs."""
    return not comparison.is_main_metric and not comparison.is_guardrail


def effective_alphas(experiment: ExperimentConfig, project: ProjectConfig) -> TwoTierAlphas:
    """The inspectable two-tier scheme (declarative-config §6).

    Under ``guardrail_correction: inherit`` (the default) guardrails count as
    tests: every non-main comparison shares the secondary budget.
    ``correction: none`` collapses both tiers to the raw alpha.

    Under ``guardrail_correction: none`` (m13 D8) a guardrail leaves that budget
    **entirely**, and that is two changes, not one: it is tested at the raw alpha,
    AND it stops counting towards the secondary divisor — which loosens alpha for
    the screening metrics that remain. Resolving only the first half would help
    guardrails and tax nothing else, i.e. half the intended scheme, with the
    persisted secondary alphas unchanged and no gate the wiser.

    The flip is inert unless the correction is Bonferroni: every other scheme
    already hands out the raw alpha, which is what a guardrail would get anyway.

    ``experiment.contrasts`` (m13 STAT-1b) decides the pair count both tiers
    divide by, and it must be the SAME declaration
    ``ExperimentConfig.contrast_pairs()`` hands the analyze stage: alphas paid
    for ``C(g,2)`` pairs while only ``g−1`` are computed is a silently
    conservative experiment, and the reverse silently breaks the FWER claim.
    """
    alpha = experiment.alpha if experiment.alpha is not None else project.statistics.alpha
    correction = (
        experiment.correction
        if experiment.correction is not None
        else project.statistics.correction
    )
    guardrail_correction = effective_guardrail_correction(experiment, project)
    groups = len(experiment.assignment.variants)
    guardrails_untiered = guardrail_correction == "none"
    # `secondary_correction: none` is D8's two halves for the OTHER metrics: the
    # raw alpha, and out of the divisor — which leaves the corrected tier to the
    # guardrails alone (the "correct only what must not break" design).
    others_untiered = effective_secondary_correction(experiment, project) == "none"
    non_main = sum(
        1
        for c in experiment.comparisons
        if not c.is_main_metric
        and not (guardrails_untiered and c.is_guardrail)
        and not (others_untiered and is_other(c))
    )
    if correction == "bonferroni":
        return two_tier_alphas(
            alpha,
            groups_count=groups,
            metrics_count=non_main,
            guardrail_alpha=alpha if guardrails_untiered else None,
            contrasts=experiment.contrasts,
            other_alpha=alpha if others_untiered else None,
        )
    # none, or a READ-time scheme (benjamini_hochberg / holm — m13 STAT-1): the row
    # carries the RAW alpha, because a step procedure's rejection of one member
    # depends on the others' p-values and therefore has no compute-time level at all
    # (stats.correction.READ_TIME_CORRECTIONS).
    return TwoTierAlphas(
        alpha=alpha,
        groups_count=groups,
        metrics_count=non_main,
        main=alpha,
        secondary=alpha,
        contrasts=experiment.contrasts,
    )


def comparison_alpha(comparison: ComparisonConfig, alphas: TwoTierAlphas) -> float:
    """The per-comparison effective alpha for one comparison's role.

    The guardrail tier is tested BEFORE the ``secondary is None`` fallback on
    purpose: under m13 D8 an experiment whose only non-main comparisons ARE
    guardrails has ``metrics_count == 0``, so ``secondary`` is ``None`` — and the
    old fallback would then hand the guardrail the MAIN alpha, the tightest level
    in the scheme, which is the exact opposite of what D8 asks for.
    """
    if comparison.is_main_metric:
        return alphas.main
    if comparison.is_guardrail and alphas.guardrail is not None:
        return alphas.guardrail
    if not comparison.is_guardrail and alphas.other is not None:
        return alphas.other
    if alphas.secondary is None:
        return alphas.main
    return alphas.secondary


def build_container(
    kind: str,
    variant: str,
    loaded: MetricLoadResult,
) -> Any:
    """One variant's loaded role arrays → the stats-core container for ``kind``.

    Shared with the explore recompute engine (m3-implementation-plan.md WP4) —
    the Tier-S cache path must build byte-identical containers to the pipeline.
    """
    roles = loaded.roles_by_variant.get(variant, {})
    if kind == "sample":
        return Sample(
            roles["value"],
            cov_array=roles.get("covariate"),
            categories_array=loaded.strata_by_variant.get(variant),
            name=variant,
        )
    if kind == "fraction":
        return Fraction(
            count=float(roles["count"].sum()),
            nobs=float(roles["nobs"].sum()),
            name=variant,
        )
    if kind == "ratio":
        return RatioSample(roles["numerator"], roles["denominator"], name=variant)
    raise AnalyzeError(f"unknown method input_kind: {kind!r}")


def trials_per_unit_note(
    experiment: str, metric: str, kind: str, loaded: MetricLoadResult
) -> str | None:
    """The cluster diagnosis (m15 MTH-4, D6): a fraction metric whose units carry
    more than one trial.

    ``build_container`` sums ``count``/``nobs`` across units and the fraction
    methods then treat every TRIAL as an independent Bernoulli draw. When ``nobs``
    counts sessions (or page views, or orders) per user, the trials inside one
    user are correlated and the standard error is too small — the textbook
    cluster error, an FPR above alpha. The fix needs no new estimator: the same
    data as a ratio metric (``count`` over ``nobs`` per unit) under
    ``ratio-delta``, whose delta-method variance is exactly the CR0
    cluster-robust variance with the unit as the cluster
    (``tests/stats/test_cluster_robust.py``).

    A WARNING for the run, deliberately not a row warning: a row warning is a
    persisted cell, and every existing fraction series would change under a
    release that moves no number (D10). ``None`` when nothing applies.
    """
    if kind != "fraction":
        return None
    most = 0.0
    for roles in loaded.roles_by_variant.values():
        nobs = roles.get("nobs")
        if nobs is not None and nobs.size:
            most = max(most, float(np.max(nobs)))
    if most <= 1.0:
        return None
    return (
        f"{experiment}/{metric}: some units carry more than one trial (nobs up to "
        f"{most:g} per unit) — the fraction test treats every trial as independent, "
        "so if one unit's trials are correlated (several sessions of one user) its "
        "interval is too narrow and its false-positive rate above alpha. Declare "
        "the metric as type: ratio (numerator = count, denominator = nobs per "
        "unit) and use ratio-delta: its variance is cluster-robust with the unit "
        "as the cluster. Measure the current setup with `abk validate`."
    )


def analyze_cutoff(
    experiment: ExperimentConfig,
    comparison: ComparisonConfig,
    metric: MetricConfig,
    loaded: MetricLoadResult,
    end_ts: datetime,
    alphas: TwoTierAlphas,
    project: ProjectConfig,
    sequential_tau2: dict[tuple[str, str], float] | None = None,
) -> list[PairOutcome]:
    """One outcome per DECLARED variant pair for one (comparison, cutoff).

    Pairs come from ``ExperimentConfig.contrast_pairs()`` and follow the
    declared variant order (first = control = ``name_1``, baseline §5
    ``combinations`` semantics); under ``contrasts: vs_control`` (m13 STAT-1b)
    the treatment-vs-treatment pairs are simply never computed — the same
    declaration that removed them from the alpha divisor. Stats-core warnings
    are captured per pair and routed into the row (plan R7), never to stderr.

    ``sequential_tau2`` (M5 WP3): when the experiment's sequential mode is on,
    ``{(name_1, name_2): tau2}`` (the frozen per-pair mixture variance, anchored to the
    first usable look) widens each supported pair's fixed CI into the always-valid one
    (``ci_kind='always_valid'``). ``None`` / a missing pair / a sequential-ineligible
    method ⇒ the fixed CI is kept unchanged.
    """
    method_cls = get_method_class(comparison.method.name)
    if method_cls.is_paired:
        raise AnalyzeError(
            f"method '{comparison.method.name}' is a paired design — the v1 "
            "pipeline serves independent-arm experiments (use the notebook API "
            "for paired data)"
        )
    if method_cls.input_kind != metric.type:
        raise AnalyzeError(
            f"method '{comparison.method.name}' expects a '{method_cls.input_kind}' "
            f"metric, got '{metric.type}' — declared in metrics/{metric.name}.yml"
        )
    alpha = comparison_alpha(comparison, alphas)

    def seed_for(name_1: str, name_2: str, n_samples: Any) -> int:
        return derive_seed(experiment.name, metric.name, name_1, name_2, end_ts, n_samples)

    return compare_pairs(
        method_name=comparison.method.name,
        params=comparison.method.params,
        alpha=alpha,
        pairs=experiment.contrast_pairs(),
        min_units=project.limits.min_units_per_arm,
        loaded=loaded,
        seed_for=seed_for,
        sequential_tau2=sequential_tau2,
    )


def compare_pairs(
    *,
    method_name: str,
    params: Mapping[str, Any],
    alpha: float,
    pairs: Sequence[tuple[str, str]],
    min_units: int,
    loaded: MetricLoadResult,
    seed_for: Callable[[str, str, Any], int] | None,
    sequential_tau2: dict[tuple[str, str], float] | None = None,
) -> list[PairOutcome]:
    """The per-pair body of :func:`analyze_cutoff`, free of the config models.

    It is the ONE implementation the pipeline and the local exploratory path
    (``abkit.local.compare_file``, m17 APP-7a) both run, so a file exported at a
    cutoff reproduces the persisted row by construction rather than by a second
    transcription that could drift.

    ``seed_for(name_1, name_2, n_samples)`` derives a resampling method's
    per-row seed (the pipeline passes ``derive_seed`` over the row identity);
    ``None`` refuses a resampling method rather than drawing an unanchored seed.
    """
    method_cls = get_method_class(method_name)
    if method_cls.is_paired:
        # Here as well as in analyze_cutoff: this body is also the local path's,
        # whose settings never passed level-2 validation, and a paired method
        # over two independent arms pairs units by POSITION — a confident,
        # meaningless number.
        raise AnalyzeError(
            f"method '{method_name}' is a paired design — it needs one unit observed "
            "under both arms, not two independent arms"
        )
    needs_seed = any(spec.name == "seed" for spec in method_cls.param_specs)
    if needs_seed and seed_for is None:
        raise AnalyzeError(
            f"method '{method_name}' resamples and needs the row identity to derive "
            "its seed — none was given"
        )

    reusable = None
    if not needs_seed:
        reusable = create_method(method_name, alpha=alpha, params=dict(params))

    outcomes: list[PairOutcome] = []
    for name_1, name_2 in pairs:
        size_1 = loaded.size(name_1)
        size_2 = loaded.size(name_2)
        if size_1 < min_units or size_2 < min_units:
            outcomes.append(
                PairOutcome(
                    name_1=name_1,
                    name_2=name_2,
                    size_1=size_1,
                    size_2=size_2,
                    result=None,
                    warnings=[
                        f"insufficient data: {size_1}/{size_2} units vs "
                        f"min_units_per_arm={min_units} — inference withheld"
                    ],
                )
            )
            continue

        group_1 = build_container(method_cls.input_kind, name_1, loaded)
        group_2 = build_container(method_cls.input_kind, name_2, loaded)

        if needs_seed:
            assert seed_for is not None  # refused above
            # Deterministic per-row seed: byte-stable re-runs; identity-excluded.
            seeded = dict(params)
            seeded["seed"] = seed_for(name_1, name_2, seeded.get("n_samples", 1000))
            method = create_method(method_name, alpha=alpha, params=seeded)
        else:
            method = reusable

        # THREAD-scoped capture (m10 WP4): `abk run` fans experiments out over
        # a ThreadPoolExecutor, and the stdlib's catch_warnings saves/restores
        # PROCESS-global state — overlapping scopes cross-attribute warnings
        # between experiments and can leave a dead recorder installed.
        with capture_warnings(AbkitStatsWarning) as caught:
            result = method.compare_pair(group_1, group_2)
        pair_warnings = [
            str(w.message) for w in caught if issubclass(w.category, AbkitStatsWarning)
        ]

        # M5 WP3: widen into the always-valid CI when the sequential mode is on and the
        # method is eligible (a symmetric-normal fixed CI). Never re-derives a variance.
        if sequential_tau2 is not None and method_cls.supports_sequential:
            tau2 = sequential_tau2.get((name_1, name_2))
            if tau2 is not None:
                result = to_always_valid(result, tau2, alpha, method=method)

        outcomes.append(
            PairOutcome(
                name_1=name_1,
                name_2=name_2,
                size_1=size_1,
                size_2=size_2,
                result=result,
                warnings=pair_warnings,
            )
        )
    return outcomes

"""Pre-launch planning (m5 WP6; m17 APP-2 as an API).

- ``sizing.py`` — the pure sizing engine over :mod:`abkit.stats.power`.
- ``plan.py`` — :func:`plan_experiment`, one experiment's plan as data
  (:class:`ExperimentPlan`, with ``to_dict()``); ``abk plan`` prints it.
- ``draft.py`` — :func:`plan_draft` (an experiment that does not exist yet,
  its assignment left as a marked placeholder) and
  :func:`plan_metric_candidates` (rank metrics by detectable effect).

Strictly read-only (D11): no lock, no ``_ab_*`` writes, and no ``click``.
"""

from __future__ import annotations

from abkit.planning.draft import (
    CandidateRanking,
    DraftComparison,
    DraftExperiment,
    DraftPlan,
    MetricCandidate,
    build_draft_config,
    draft_yaml,
    method_choices,
    plan_draft,
    plan_metric_candidates,
)
from abkit.planning.plan import (
    ExperimentPlan,
    PlanLimits,
    PlanningError,
    PlanOptions,
    plan_experiment,
    validate_plan_inputs,
)
from abkit.planning.sizing import (
    ArrivalCurve,
    AsnResult,
    BaselineMoments,
    ComparisonPlan,
    RuntimePlan,
    SizingResult,
    asn_for,
    parse_baseline_overrides,
    runtime_for,
    size_comparison,
)

__all__ = [
    "AsnResult",
    "BaselineMoments",
    "CandidateRanking",
    "ComparisonPlan",
    "DraftComparison",
    "DraftExperiment",
    "DraftPlan",
    "ExperimentPlan",
    "MetricCandidate",
    "PlanLimits",
    "PlanOptions",
    "PlanningError",
    "ArrivalCurve",
    "RuntimePlan",
    "SizingResult",
    "asn_for",
    "build_draft_config",
    "draft_yaml",
    "parse_baseline_overrides",
    "method_choices",
    "plan_draft",
    "plan_experiment",
    "plan_metric_candidates",
    "runtime_for",
    "size_comparison",
    "validate_plan_inputs",
]

"""Planning before an experiment exists (m17 APP-2): drafts and candidate metrics.

A product manager plans an experiment before anyone has written its YAML or
its assignment query. Two entries serve that:

* :func:`plan_draft` takes a :class:`DraftExperiment` (metrics, arms and split,
  timezone, intended start, duration, and EITHER a traffic figure or the
  metric history), builds an in-memory :class:`ExperimentConfig` whose
  assignment is the marked placeholder (``UNFILLED_ASSIGNMENT``), and plans it
  with the SAME :func:`~abkit.planning.plan.plan_experiment` an existing
  experiment gets. It also emits that config as YAML, with the assignment
  left unfilled: an ordinary load refuses it until someone writes the query
  (m17 D6).
* :func:`plan_metric_candidates` ranks metrics by how small an effect the
  planned duration could detect on each, to help choose the primary metric.

**What the history estimates, stated exactly** (m17 review #17). Planning never
renders the assignment, so the history read is POPULATION-wide: every unit the
metric's SQL yields over a window EQUAL TO THE PLANNED DURATION, in whole days,
ending at local midnight of the start day.
- Traffic is that DISTINCT-unit count divided by the duration — units, never a
  fraction metric's trials. It is an upper bound on exposure, and only under
  that window condition — which is why the window is not a separate knob.
- A CUPED comparison takes its covariate correlation from the population's own
  pre-period (since ``0.14.6``); the plan says when it is sized on raw variance.
- Ratio and rank comparisons are refused by sizing and listed as such, never
  dropped. A resampling (bootstrap-family) comparison is refused too, unless the
  caller asks for the approximation (``plan_draft(approximate=True)``, the web's
  plan page): it is then SIZED as the project's closed-form method for its
  metric type, says so on its line, and keeps its own method in the YAML.
- Guardrails are chosen for harm, not sensitivity, so a ranking says nothing
  about which guardrail to pick.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from abkit.config.experiment_config import (
    ALLOW_UNFILLED_ASSIGNMENT,
    UNFILLED_ASSIGNMENT,
    ExperimentConfig,
    TrafficForecast,
)
from abkit.config.project_config import ProjectConfig
from abkit.planning.plan import (
    ExperimentPlan,
    PlanLimits,
    PlanningError,
    PlanOptions,
    _check_history_until,
    _check_ranges,
    history_reader,
    is_resampling,
    plan_experiment,
    preflight,
    resolve_audience,
)
from abkit.planning.sizing import FRACTION, SAMPLE, size_comparison
from abkit.stats import get_method_class


class DraftComparison(BaseModel):
    """One metric the draft would measure. ``method`` defaults by metric type."""

    model_config = ConfigDict(extra="forbid")

    metric: str
    is_main_metric: bool = False
    is_guardrail: bool = False
    method: dict[str, Any] | None = Field(
        default=None,
        description="{name, params}; default: statistics.method_defaults for the metric's type",
    )
    min_effect: float | None = Field(default=None, gt=0)
    desired_direction: Literal["increase", "decrease"] = "increase"


class DraftExperiment(BaseModel):
    """What a planner knows before the experiment exists (m17 APP-2).

    Exactly the planning inputs, and nothing a plan does not read: no
    assignment query (it does not exist yet), no notification routing.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = "draft"
    unit_key: str = "user_id"
    variants: list[str] = Field(..., min_length=2)
    control: str | None = None
    expected_split: dict[str, float] | None = Field(
        default=None, description="default: an even split over `variants`"
    )
    contrasts: Literal["all_pairs", "vs_control"] = "all_pairs"
    timezone: str = "UTC"
    start_ts: date | datetime = Field(..., description="the intended start")
    duration_days: int = Field(..., ge=1, le=366)
    cadence: str = "1d"
    data_lag: str | None = Field(
        default=None, description="required for a sub-day cadence, as in an experiment"
    )
    interval_anchor: str | None = Field(
        default=None, description="midnight (default) | start | an explicit local instant"
    )
    alpha: float | None = Field(default=None, gt=0, lt=1)
    correction: Literal["none", "bonferroni", "benjamini_hochberg", "holm"] | None = None
    guardrail_correction: Literal["inherit", "none"] | None = Field(
        default=None, description="none: safety metrics at the raw alpha (default: the project's)"
    )
    secondary_correction: Literal["inherit", "none"] | None = Field(
        default=None,
        description=(
            "none: the metrics that are neither main nor safety at the raw alpha, and out "
            "of the divisor (default: the project's)"
        ),
    )
    sequential: bool = False
    comparisons: list[DraftComparison] = Field(..., min_length=1)
    traffic_per_day: float | None = Field(
        default=None, gt=0, description="total units/day across all arms"
    )
    from_history: bool = Field(
        default=False,
        description=(
            "derive baselines (and, without traffic_per_day, the traffic) from the "
            "metric history over the planned duration before the start"
        ),
    )
    audience: str | None = Field(
        default=None,
        description=(
            "who the change reaches (an audience from audiences/): the history is read "
            "for exactly these people, and the traffic is their measured daily inflow. "
            "Implies from_history; unset reads everyone the metric sees"
        ),
    )
    traffic_share: float | None = Field(
        default=None,
        gt=0,
        le=1,
        description=(
            "the share of the traffic the change reaches, in (0, 1] — of the measured "
            "inflow, of the forecast, or of traffic_per_day"
        ),
    )
    forecast: TrafficForecast | None = Field(
        default=None,
        description=(
            "how many people will come when history is not the answer (a campaign, a "
            "new market, a season): per_day, or total over days, with an optional note. "
            "Saved with the experiment"
        ),
    )
    history_until: date | None = Field(
        default=None,
        description=(
            "'Numbers from': read the history window up to this day instead of up to "
            "the start — e.g. a past campaign like this one"
        ),
    )

    @field_validator("start_ts", mode="before")
    @classmethod
    def no_epoch_ints(cls, value: Any) -> Any:
        # The ExperimentConfig rule (m10): an unquoted 20240101 is not a date.
        if isinstance(value, int | float) and not isinstance(value, bool):
            raise ValueError("start_ts must be a date or a timestamp, not a number")
        return value

    @model_validator(mode="after")
    def needs_traffic_or_history(self) -> DraftExperiment:
        if self.audience is not None:
            # An audience IS a history read: there is nothing to plan it on otherwise.
            self.from_history = True
        if self.forecast is not None and self.traffic_per_day is not None:
            raise ValueError(
                "traffic_per_day is a per-day forecast already: give forecast or "
                "traffic_per_day, not both"
            )
        if self.traffic_per_day is None and self.forecast is None and not self.from_history:
            raise ValueError(
                "a draft needs traffic_per_day, a forecast or from_history: true — "
                "planning never reads an assignment that does not exist yet"
            )
        if self.history_until is not None and not self.from_history:
            raise ValueError("history_until says where the history window ends: it needs history")
        return self

    @property
    def horizon_ts(self) -> date | datetime:
        return self.start_ts + timedelta(days=self.duration_days)

    def _saved_forecast(self) -> dict[str, Any]:
        """The forecast as the experiment keeps it: with the share the change reaches,
        so the check after launch holds the cohort against the right number."""
        assert self.forecast is not None
        saved = self.forecast.model_dump(exclude_none=True)
        if self.traffic_share is not None:
            # the share this plan used: an explicit one wins over the forecast's
            saved.pop("share", None)
            if self.traffic_share < 1.0:
                saved["share"] = self.traffic_share
        return saved

    def config_data(self, project: ProjectConfig, metrics: Mapping[str, Any]) -> dict[str, Any]:
        """The ExperimentConfig mapping this draft stands for (assignment unfilled)."""
        split = self.expected_split or {v: 1.0 / len(self.variants) for v in self.variants}
        assignment: dict[str, Any] = {
            "query": UNFILLED_ASSIGNMENT,
            "variants": list(self.variants),
            "expected_split": dict(split),
        }
        if self.control is not None:
            assignment["control"] = self.control
        comparisons = []
        for comparison in self.comparisons:
            entry: dict[str, Any] = {
                "metric": comparison.metric,
                "method": comparison.method
                or project.statistics.method_for(_metric_type(metrics, comparison.metric)),
            }
            if comparison.is_main_metric:
                entry["is_main_metric"] = True
            if comparison.is_guardrail:
                entry["is_guardrail"] = True
            if comparison.min_effect is not None:
                entry["min_effect"] = comparison.min_effect
            # always written: an omitted direction is a level-2 warning
            entry["desired_direction"] = comparison.desired_direction
            comparisons.append(entry)
        data: dict[str, Any] = {
            "name": self.name,
            "status": "design",
            "start_ts": self.start_ts,
            "horizon_ts": self.horizon_ts,
            "unit_key": self.unit_key,
            "cadence": self.cadence,
            "timezone": self.timezone,
            "assignment": assignment,
            "contrasts": self.contrasts,
            **({"audience": self.audience} if self.audience is not None else {}),
            **({"forecast": self._saved_forecast()} if self.forecast is not None else {}),
            "comparisons": comparisons,
        }
        if self.data_lag is not None:
            data["data_lag"] = self.data_lag
        if self.interval_anchor is not None:
            data["interval_anchor"] = self.interval_anchor
        if self.alpha is not None:
            data["alpha"] = self.alpha
        if self.correction is not None:
            data["correction"] = self.correction
        if self.guardrail_correction is not None:
            data["guardrail_correction"] = self.guardrail_correction
        if self.secondary_correction is not None:
            data["secondary_correction"] = self.secondary_correction
        if self.sequential:
            data["sequential"] = {"enabled": True, "scheme": "always_valid"}
        return data


def _metric_type(metrics: Mapping[str, Any], name: str) -> str:
    metric = metrics.get(name)
    if metric is None:
        raise PlanningError(f"metric '{name}' is not in the project's metric library")
    return str(metric.type)


def build_draft_config(
    draft: DraftExperiment,
    *,
    project: ProjectConfig,
    metrics: Mapping[str, Any],
    audiences: Mapping[str, Any] | None = None,
) -> ExperimentConfig:
    """The in-memory ExperimentConfig for *draft*, its assignment a placeholder.

    Validated as ``abk run --steps validate`` would validate it, so nothing is
    planned that the pipeline would refuse once the assignment is written:
    level 1 (the one exception the validation context admits is the unfilled
    assignment) and level 2 (metric references, the method's input kind, the
    CUPED rules, an asymmetric interval under sequential, the cadence gates) —
    everything but the SQL render smoke, which would render the placeholder.
    """
    from pydantic import ValidationError

    from abkit.config.validator import validate_experiment_level2

    try:
        experiment = ExperimentConfig.model_validate(
            draft.config_data(project, metrics),
            context={ALLOW_UNFILLED_ASSIGNMENT: True},
        )
    except PlanningError:
        raise
    except ValidationError as exc:
        # The fields at fault, not pydantic's dump of the whole input.
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'draft'}: {error['msg']}"
            for error in exc.errors()
        )
        raise PlanningError(f"the draft is not a valid experiment: {problems}") from exc
    report = validate_experiment_level2(
        experiment, dict(metrics), project, render_smoke=False, audiences=audiences or {}
    )
    if report.errors:
        raise PlanningError("the draft would be refused by `abk run`: " + "; ".join(report.errors))
    return experiment


def draft_yaml(
    draft: DraftExperiment, *, project: ProjectConfig, metrics: Mapping[str, Any]
) -> str:
    """The draft as an experiment YAML, assignment unfilled (m17 D6).

    ``abk run``/``abk plan`` refuse it as written: the placeholder query is
    rejected at load until someone writes the real one.
    """
    data = draft.config_data(project, metrics)
    for key in ("start_ts", "horizon_ts"):
        value = data[key]
        data[key] = value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    header = (
        "# Drafted by the abkit planner. The assignment query below is a placeholder:\n"
        "# replace it with the SQL that returns one row per unit (unit_key, variant,\n"
        "# exposure_ts). Until then this file is refused at load, on purpose.\n"
    )
    # No line wrapping: the placeholder must stay one string a person can find.
    return header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=float("inf"))


@dataclass(frozen=True)
class DraftPlan:
    """A draft's plan, the YAML it would be saved as, and what the traffic means."""

    plan: ExperimentPlan
    yaml: str
    notes: tuple[str, ...]
    #: ``{metric: (method, sized_as)}``: lines sized as another method (``approximate``)
    sized_as: Mapping[str, tuple[str, str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out = self.plan.to_dict()
        for comparison in out["comparisons"]:
            stand_in = self.sized_as.get(comparison["metric"])
            if stand_in is None:
                continue
            method, sized = stand_in
            comparison["method"] = method
            comparison["sized_as"] = sized
            comparison["notes"].append(
                f"{method} has no power formula: this line is sized as {sized}, which "
                f"compares the same averages — close on groups this large. "
                f"`abk validate --inject-effect` measures {method}'s power exactly"
            )
        # A draft's baseline `n` is an override or a population, never a sample
        # this experiment collected, so "already powered at it" means nothing
        # here; `fits_horizon` is the answer a draft has.
        for comparison in out["comparisons"]:
            comparison["powered_at_baseline_n"] = None
            for contrast in comparison["contrasts"]:
                contrast["powered"] = None
        out["draft"] = {"yaml": self.yaml, "notes": list(self.notes)}
        return out


def plan_draft(
    draft: DraftExperiment,
    *,
    project: ProjectConfig,
    project_root: Path,
    metrics_by_name: Mapping[str, Any],
    manager: Any,
    options: PlanOptions = PlanOptions(),
    limits: PlanLimits | None = None,
    audiences_by_name: Mapping[str, Any] | None = None,
    approximate: bool = False,
) -> DraftPlan:
    """Plan *draft* exactly as an experiment with the same fields is planned.

    ``approximate`` sizes a resampling comparison as its type's closed-form
    method instead of refusing it (:func:`_approximate_resampling`); the line
    says so and the YAML keeps the method that was asked for.

    *options* carries what a plan of an existing experiment takes too (a target
    MDE, power, alpha, baseline overrides, an arrival-rate override). The
    history window is the DRAFT's (``from_history`` reads the planned
    duration), so ``options.from_history`` is ignored. An
    ``options.arrival_rate`` override wins over the draft's
    ``traffic_per_day``, exactly as ``--arrival-rate`` wins over a derived rate
    — which is what makes a draft equal to an existing experiment, given the
    same overrides, plan identically (m17 APP-2 DoD).
    """
    cap = None if limits is None else limits.max_comparisons
    if cap is not None and len(draft.comparisons) > cap:
        raise PlanningError(
            f"{len(draft.comparisons)} comparisons is more than this server's limit of {cap} "
            "per plan — refused, not truncated",
            param_hint="comparisons",
        )
    experiment = build_draft_config(
        draft, project=project, metrics=metrics_by_name, audiences=audiences_by_name
    )
    notes: list[str] = []
    from_history = f"{draft.duration_days}d" if draft.from_history else None
    history: Any = None
    until = options.history_until or draft.history_until
    if until is not None:
        _check_history_until(until)
    if options.forecast is not None and options.arrival_rate is not None:
        raise PlanningError(
            "arrival_rate is a per-day forecast already: give one traffic figure",
            param_hint="arrival_rate",
        )
    # An override wins over the draft, exactly as on an experiment's plan.
    forecast = options.forecast or (draft.forecast if options.arrival_rate is None else None)
    if options.arrival_rate is not None:
        rate: float | None = options.arrival_rate
        rate_source = options.arrival_rate_source
    elif forecast is not None:
        rate, rate_source = None, None
    else:
        rate = draft.traffic_per_day
        rate_source = None if rate is None else f"traffic {rate:g}/day (as given)"
    share_applied = False
    period = (
        f"the {draft.duration_days} days before the start"
        if until is None
        else f"the {draft.duration_days} days before {until.isoformat()}"
    )
    if draft.from_history:
        if limits is not None and limits.max_history_days is not None:
            if draft.duration_days > limits.max_history_days:
                raise PlanningError(
                    f"a {draft.duration_days}-day history window is longer than this "
                    f"server's {limits.max_history_days}-day limit — refused, not "
                    "shortened (a shorter window is a different baseline)",
                    param_hint="duration_days",
                )
        grid = _grid(experiment, project, limits)
        audience = resolve_audience(experiment, None, audiences_by_name)
        history = history_reader(
            experiment,
            metrics_by_name,
            project_root,
            manager,
            grid,
            f"{draft.duration_days}d",
            audience=audience,
            expose_errors=limits is None or limits.expose_errors,
            until=until,
        )
        share = draft.traffic_share or 1.0
        if audience is not None:
            if rate is None and forecast is None:
                notes.append(
                    f"traffic is the audience's measured inflow: the people who entered "
                    f"'{audience.name}' day by day over {period}, so someone who comes "
                    "back is counted once"
                    + ("" if share == 1.0 else f", times the {share:.0%} the change reaches")
                )
        else:
            if rate is None and forecast is None:
                rate, rate_source = _history_traffic(experiment, draft, history, period)
                if share != 1.0:
                    rate *= share
                    rate_source = f"{rate_source} × {share:.0%} reached"
                    share_applied = True
                notes.append(
                    f"traffic is the distinct units in the main metric's population over "
                    f"{period}, divided by {draft.duration_days} — an UPPER bound on "
                    "exposure, and only because the window equals the planned duration"
                    + ("" if share == 1.0 else f"; times the {share:.0%} the change reaches")
                )
    sizing_experiment, sized_as = experiment, {}
    if approximate:
        sizing_experiment, sized_as = _approximate_resampling(draft, project, metrics_by_name)
    plan = plan_experiment(
        sizing_experiment,
        project=project,
        project_root=project_root,
        metrics_by_name=metrics_by_name,
        manager=manager,
        options=PlanOptions(
            metric=options.metric,
            mde=options.mde,
            power=options.power,
            alpha=options.alpha,
            baselines=options.baselines,
            from_history=from_history,
            arrival_rate=rate,
            arrival_rate_source=rate_source,
            audience=draft.audience,
            # The population traffic above already carries the share; every
            # other traffic (an inflow, a forecast, a typed rate) takes it here.
            traffic_share=None if share_applied else draft.traffic_share,
            forecast=forecast,
            history_until=until,
        ),
        limits=limits,
        history=history,
        audiences_by_name=audiences_by_name,
    )
    return DraftPlan(
        plan=plan,
        yaml=draft_yaml(draft, project=project, metrics=metrics_by_name),
        notes=tuple(notes),
        sized_as=sized_as,
    )


def _approximate_resampling(
    draft: DraftExperiment, project: ProjectConfig, metrics: Mapping[str, Any]
) -> tuple[ExperimentConfig, dict[str, tuple[str, str]]]:
    """The draft as it is SIZED when a resampling method stands in for nothing.

    A bootstrap-family comparison has no power formula, so it is sized as the
    project's closed-form method for its metric type (its ``test_type`` kept),
    and ``{metric: (method, sized_as)}`` says which lines were. Only resampling
    methods (``is_resampling``): a rank method measures a different quantity,
    so sizing it as a t-test would size the wrong effect, and it stays refused.
    The returned config is for sizing only — the YAML keeps the draft's methods.
    """
    sized_as: dict[str, tuple[str, str]] = {}
    comparisons: list[DraftComparison] = []
    for comparison in draft.comparisons:
        method = comparison.method or project.statistics.method_for(
            _metric_type(metrics, comparison.metric)
        )
        cls = get_method_class(str(method["name"]))
        substitute = project.statistics.method_for(_metric_type(metrics, comparison.metric))
        sub_cls = get_method_class(str(substitute["name"]))
        if is_resampling(cls) and not sub_cls.requires_samples and not cls.is_paired:
            params = dict(substitute.get("params") or {})
            test_type = (method.get("params") or {}).get("test_type")
            if test_type is not None and any(s.name == "test_type" for s in sub_cls.param_specs):
                params["test_type"] = test_type
            substitute = {"name": substitute["name"], **({"params": params} if params else {})}
            sized_as[comparison.metric] = (str(method["name"]), str(substitute["name"]))
            comparison = comparison.model_copy(update={"method": substitute})
        comparisons.append(comparison)
    if not sized_as:
        return build_draft_config(draft, project=project, metrics=metrics), {}
    stand_in = draft.model_copy(update={"comparisons": comparisons})
    return build_draft_config(stand_in, project=project, metrics=metrics), sized_as


def _grid(experiment: ExperimentConfig, project: ProjectConfig, limits: PlanLimits | None) -> Any:
    """The draft's grid, through the same refusals a plan applies (``preflight``)."""
    _comparisons, grid = preflight(
        experiment, project=project, options=PlanOptions(), limits=limits
    )
    return grid


def _history_traffic(
    experiment: ExperimentConfig,
    draft: DraftExperiment,
    history: Any,
    period: str | None = None,
) -> tuple[float, str]:
    """Units/day from the main metric's population over the planned duration."""
    main = next((c for c in experiment.comparisons if c.is_main_metric), experiment.comparisons[0])
    input_kind = get_method_class(main.method.name).input_kind
    if input_kind not in ("fraction", "sample"):
        raise PlanningError(
            f"no traffic: the main metric '{main.metric}' is a {input_kind} metric, which the "
            "history read cannot count units for — pass traffic_per_day",
            param_hint="traffic_per_day",
        )
    kind = FRACTION if input_kind == "fraction" else SAMPLE
    moments = history.moments(main, kind)
    units = history.units.get(main.metric)
    if moments is None or units is None:
        reason = history.failures.get(main.metric, "the window returned no rows")
        raise PlanningError(
            f"no traffic: the history read of '{main.metric}' failed ({reason}) — pass "
            "traffic_per_day",
            param_hint="traffic_per_day",
        )
    return (
        units / draft.duration_days,
        f"history: {units:,} distinct units over "
        f"{period or f'the {draft.duration_days} days before the start'}",
    )


# ── candidate ranking ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class MetricCandidate:
    """One candidate's sensitivity, or why it cannot be ranked."""

    metric: str
    metric_type: str
    method: str
    rankable: bool
    reason: str | None
    baseline: float | None
    units: float | None
    achievable_mde: float | None
    notes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        from abkit.planning.plan import _json_num

        return {
            "metric": self.metric,
            "type": self.metric_type,
            "method": self.method,
            "rankable": self.rankable,
            "reason": self.reason,
            "baseline": _json_num(self.baseline),
            "units": _json_num(self.units),
            "achievable_mde": _json_num(self.achievable_mde),
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class CandidateRanking:
    """Candidates sorted most-sensitive first; the unrankable ones after, in order."""

    candidates: tuple[MetricCandidate, ...]
    alpha: float
    power: float
    caveats: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "alpha": self.alpha,
            "power": self.power,
            "test_type": "relative",
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "caveats": list(self.caveats),
        }


def method_choices(project: ProjectConfig) -> dict[str, list[dict[str, Any]]]:
    """The methods a draft can declare, per metric type, and how each is sized.

    Derived from the registry (methods are plugins): every unpaired method whose
    input kind is the type's. ``sizing`` is ``exact`` (a power formula),
    ``approx`` (a resampling method, sized as the type's default under
    ``plan_draft(approximate=True)``) or ``none`` (refused by sizing: a ratio or a
    rank method). The type's default comes first.
    """
    from abkit.stats import available_methods

    out: dict[str, list[dict[str, Any]]] = {}
    for metric_type in ("fraction", "sample", "ratio"):
        default = str(project.statistics.method_for(metric_type)["name"])
        default_cls = get_method_class(default)
        rows = []
        for name in available_methods():
            cls = get_method_class(name)
            if cls.is_paired or cls.input_kind != metric_type:
                continue
            if cls.input_kind == "ratio" or (cls.requires_samples and not is_resampling(cls)):
                sizing = "none"
            elif cls.requires_samples:
                sizing = "none" if default_cls.requires_samples else "approx"
            else:
                sizing = "exact"
            rows.append({"name": name, "sizing": sizing, "default": name == default})
        rows.sort(key=lambda r: (not r["default"], r["sizing"] != "exact", r["name"]))
        out[metric_type] = rows
    return out


RANKING_CAVEATS = (
    "the MDE is RELATIVE and achievable at the population the planned duration "
    "yields — the real cohort is a subset, so read it as a lower bound",
    "no covariate correlation comes from history: a CUPED metric is ranked as a plain t-test",
    "rank chooses the PRIMARY metric; guardrails are chosen for harm, not sensitivity",
)


def plan_metric_candidates(
    draft: DraftExperiment,
    candidates: Sequence[str],
    *,
    project: ProjectConfig,
    project_root: Path,
    metrics_by_name: Mapping[str, Any],
    manager: Any,
    power: float | None = None,
    limits: PlanLimits | None = None,
    audiences_by_name: Mapping[str, Any] | None = None,
) -> CandidateRanking:
    """Rank *candidates* by the relative effect the planned duration could detect.

    Each candidate is read over the draft's history window (its duration,
    before its start) and sized as the draft's main metric would be, at the
    draft's per-comparison alpha, with the method ``method_defaults`` gives its
    type. Ratio metrics and resampling methods are listed "not rankable" with
    the reason, never dropped. The draft's own ``comparisons`` are ignored:
    the candidates ARE the comparisons being chosen.
    """
    _check_ranges(alpha=None, power=power, mde=None, arrival_rate=None)
    names = list(dict.fromkeys(candidates))
    if not names:
        raise PlanningError("no candidate metrics given", param_hint="candidates")
    cap = None if limits is None else limits.max_candidates
    if cap is not None and len(names) > cap:
        raise PlanningError(
            f"{len(names)} candidate metrics is more than this server's limit of {cap} "
            "per call — refused, not truncated (a ranking of a subset would read as the "
            "whole ranking)",
            param_hint="candidates",
        )
    if limits is not None and limits.max_history_days is not None:
        if draft.duration_days > limits.max_history_days:
            raise PlanningError(
                f"a {draft.duration_days}-day history window is longer than this server's "
                f"{limits.max_history_days}-day limit",
                param_hint="duration_days",
            )
    probe = draft.model_copy(
        update={
            "comparisons": [DraftComparison(metric=names[0], is_main_metric=True)],
            "from_history": True,
            "traffic_per_day": None,
        }
    )
    experiment = build_draft_config(
        probe, project=project, metrics=metrics_by_name, audiences=audiences_by_name
    )
    grid = _grid(experiment, project, limits)
    audience = resolve_audience(experiment, None, audiences_by_name)
    if draft.history_until is not None:
        _check_history_until(draft.history_until)
    history = history_reader(
        experiment,
        metrics_by_name,
        project_root,
        manager,
        grid,
        f"{draft.duration_days}d",
        audience=audience,
        expose_errors=limits is None or limits.expose_errors,
        until=draft.history_until,
    )
    from abkit.pipeline import effective_alphas

    alpha = effective_alphas(experiment, project).main
    power = power if power is not None else project.statistics.power

    ranked: list[MetricCandidate] = []
    unranked: list[MetricCandidate] = []
    for name in names:
        candidate = _rank_one(name, project, metrics_by_name, history, alpha, power)
        (ranked if candidate.rankable else unranked).append(candidate)
    # By MAGNITUDE: a negative baseline gives a negative relative MDE, and a
    # signed sort would rank it first whatever its size.
    ranked.sort(
        key=lambda c: abs(c.achievable_mde) if c.achievable_mde is not None else float("inf")
    )
    caveats = RANKING_CAVEATS
    if audience is not None:
        caveats = (
            f"the MDE is RELATIVE and achievable over the audience '{audience.name}' in the "
            "planned duration",
            *RANKING_CAVEATS[1:],
        )
    return CandidateRanking(
        candidates=tuple(ranked + unranked), alpha=alpha, power=power, caveats=caveats
    )


def _rank_one(
    name: str,
    project: ProjectConfig,
    metrics: Mapping[str, Any],
    history: Any,
    alpha: float,
    power: float,
) -> MetricCandidate:
    from abkit.config.experiment_config import ComparisonConfig

    metric_type = _metric_type(metrics, name)
    spec = project.statistics.method_for(metric_type)
    method_cls = get_method_class(spec["name"])
    notes: list[str] = []

    def unrankable(reason: str) -> MetricCandidate:
        return MetricCandidate(name, metric_type, spec["name"], False, reason, None, None, None, ())

    if metric_type == "ratio" or method_cls.input_kind == "ratio":
        return unrankable("ratio metric — no versioned power formula, so no MDE to rank by")
    if method_cls.requires_samples:
        family = (
            "resampling"
            if any(param.name == "seed" for param in method_cls.param_specs)
            else "rank"
        )
        return unrankable(f"{family} method — no closed-form power to rank by")
    if method_cls.is_paired:
        return unrankable("paired design — not sized pre-launch")
    method_name = spec["name"]
    if method_cls.requires_covariate:
        notes.append(f"{method_name} ranked as a plain t-test (history carries no covariate)")
    kind = FRACTION if method_cls.input_kind == "fraction" else SAMPLE
    comparison = ComparisonConfig.model_validate(
        {"metric": name, "is_main_metric": True, "method": spec}
    )
    moments = history.moments(comparison, kind)
    if moments is None:
        reason = history.failures.get(name, "the history window returned no rows")
        return unrankable(f"no history — {reason}")
    result = size_comparison(
        moments, test_type="relative", alpha=alpha, power=power, target_mde=None, plan_ratio=1.0
    )
    if moments.baseline < 0:
        notes.append(
            "the baseline is negative, so the relative MDE carries its sign — ranked by "
            "magnitude"
        )
    if moments.baseline == 0:
        notes.append(
            "the baseline is zero over the history window, so no RELATIVE effect is "
            "detectable — it ranks last, which says nothing about an absolute one"
        )
    return MetricCandidate(
        metric=name,
        metric_type=metric_type,
        method=method_name,
        rankable=True,
        reason=None,
        baseline=moments.baseline,
        units=history.units.get(name),
        achievable_mde=result.achievable_mde,
        notes=tuple(notes),
    )

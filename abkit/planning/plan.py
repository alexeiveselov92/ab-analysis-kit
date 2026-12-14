"""``abk plan`` as an API (m17 APP-2): one experiment's pre-launch plan, as data.

Until ``0.10.0`` the planner lived inside the CLI command and could only print:
its helpers raised ``click`` exceptions and the command ended in
``SystemExit``. The result was already structured (:class:`ComparisonPlan`,
:class:`SizingResult`, :class:`RuntimePlan`, :class:`AsnResult`), so the
extraction is a MOVE, not a rewrite:
- the engine bodies below are the CLI's, verbatim, apart from two changes.
  A refusal raises :class:`PlanningError` instead of a ``click`` exception,
  and the history render takes the project root and metric configs instead
  of a CLI context;
- ``abk plan`` is now a printer over :func:`plan_experiment`, and its text is
  pinned byte for byte by ``tests/cli/test_plan_golden.py``, a golden captured
  from the pre-extraction code;
- the doors (stdio ``abk mcp``, hosted ``abk serve``) call the same function
  and serialize :meth:`ExperimentPlan.to_dict`.

**Nothing here computes a new number** (m17 §0.2 point 1). Every figure comes
from ``planning/sizing.py`` with the constants it already had, and nothing is
clamped silently. A bounded caller (a hosted door) passes :class:`PlanLimits`,
and a request over a limit is REFUSED, never shrunk: shrinking a history window
or a trajectory count would change the number.

Strictly read-only (m5 D11): no lock, no ``_ab_*`` writes. The caller owns the
manager and closes it.

Runtime / ASN (m6 WP-A): each sizable comparison also reports days-to-required-N
from a unit-arrival rate (derived read-only from the cohort source — the
persisted ``_ab_exposures`` copy under ``assignment.cohort_copy.enabled``,
otherwise a fresh snapshot of the live assignment source — or supplied as an
override) and, for a ``sequential.enabled`` design, the always-valid average
sample number. No arrival data ⇒ runtime SKIPPED, never invented.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from abkit.config.experiment_config import ExperimentConfig, TrafficForecast
from abkit.config.project_config import ProjectConfig
from abkit.core.period_planner import GridLimitExceeded, tz_midnight_utc
from abkit.pipeline import comparison_alpha, effective_alphas
from abkit.planning.sizing import (
    FRACTION,
    SAMPLE,
    SUSPICIOUS_RESIDUAL_VARIANCE_SHARE,
    ArrivalCurve,
    AsnResult,
    BaselineMoments,
    ComparisonPlan,
    ContrastSizing,
    RuntimePlan,
    SizingResult,
    asn_for,
    is_powered,
    moments_from_override,
    parse_baseline_overrides,
    runtime_for,
    size_comparison,
)
from abkit.stats import TwoTierAlphas, get_method_class
from abkit.stats.base import BaseMethod
from abkit.stats.correction import READ_TIME_CORRECTIONS


class PlanningError(ValueError):
    """A refusal the caller can fix: a bad option, an unknown metric, a grid
    over its limit, a request over a door's bound.

    ``param_hint`` names the option at fault (``"--baseline"``), so the CLI can
    say ``Invalid value for '--baseline'`` exactly as it always has, and an MCP
    door can name the argument. ``None`` means the request as a whole.
    """

    def __init__(self, message: str, param_hint: str | None = None) -> None:
        super().__init__(message)
        self.param_hint = param_hint


@dataclass(frozen=True)
class PlanLimits:
    """A door's bounds on one planning call (m17 D12, review #18).

    Every field is ``None`` (unbounded) by default, which is the CLI: an
    operator at a terminal may plan what they like. A hosted door sets them,
    and a request over one is refused with a message naming the limit.
    """

    #: The longest ``--from-history`` window, in whole days.
    max_history_days: int | None = None
    #: The most metrics one candidate-ranking call may take.
    max_candidates: int | None = None
    #: The most looks one plan may enumerate. It is also what bounds the ASN's
    #: memory: the Monte-Carlo holds ``ASN_TRAJECTORIES × looks`` floats per
    #: array, about 0.8 GB per array at 5000 looks (the project's own cap).
    max_looks: int | None = None
    #: The most comparisons one plan (or draft) may size; each one with a
    #: history window is a population render.
    max_comparisons: int | None = None
    #: Whether a refusal may quote the underlying error verbatim. A warehouse
    #: driver's message can carry SQL and a missing file's message a server
    #: path, so a hosted door sets this ``False`` and the reply names only the
    #: error's type (the full text belongs in the server's log).
    expose_errors: bool = True

    # Deferred to APP-4, which owns the pool: a per-call cap on units
    # materialized (`--max-units-per-call`). The cohort snapshot and the
    # population render load whole result sets today, and a cap needs a hook in
    # the loaders, not here.


@dataclass(frozen=True)
class PlanOptions:
    """Everything a plan takes besides the experiment and the warehouse.

    ``baselines`` is the parsed ``--baseline`` overrides, by metric.
    ``arrival_rate`` is TOTAL traffic per day across all arms.
    """

    metric: str | None = None
    mde: float | None = None
    power: float | None = None
    alpha: float | None = None
    baselines: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    from_history: str | None = None
    arrival_rate: float | None = None
    #: How the runtime line names *arrival_rate* (default: ``--arrival-rate X/day``).
    arrival_rate_source: str | None = None
    #: Plan on this audience (``audiences/<name>.yml``) instead of the population:
    #: needs ``from_history``. ``None`` falls back to the experiment's own
    #: ``audience:``; ``"all"`` forces the population read.
    audience: str | None = None
    #: The share of the traffic the change reaches, in (0, 1] — of an audience's
    #: measured inflow, of a forecast, or of a typed ``arrival_rate``.
    traffic_share: float | None = None
    #: How many people come when history is not the answer (a campaign, a new
    #: market): wins over the experiment's own ``forecast:``. Not beside
    #: ``arrival_rate``, which is the same statement with fewer words.
    forecast: TrafficForecast | None = None
    #: "Numbers from": the history window ends at this day instead of at the
    #: start (a past campaign, a season). Needs ``from_history``.
    history_until: date | None = None


def validate_plan_inputs(
    *,
    alpha: float | None,
    power: float | None,
    mde: float | None,
    arrival_rate: float | None,
    baseline_specs: Sequence[str],
    from_history: str | None,
    limits: PlanLimits | None = None,
) -> dict[str, dict[str, float]]:
    """Validate the raw options in ``abk plan``'s order; return the parsed baselines.

    The order is the CLI's, and it is part of the output: with two faults, the
    first one checked is the one reported.
    """
    _check_ranges(alpha=alpha, power=power, mde=mde, arrival_rate=arrival_rate)
    try:
        overrides = parse_baseline_overrides(tuple(baseline_specs))
    except ValueError as exc:
        raise PlanningError(str(exc), param_hint="--baseline") from exc
    if from_history is not None:
        _validate_history_interval(from_history, limits)
    return overrides


def _check_ranges(
    *,
    alpha: float | None,
    power: float | None,
    mde: float | None,
    arrival_rate: float | None,
) -> None:
    if alpha is not None and not 0.0 < alpha < 1.0:
        raise PlanningError(f"--alpha must be in (0, 1), got {alpha}", param_hint="--alpha")
    if power is not None and not 0.0 < power < 1.0:
        raise PlanningError(f"--power must be in (0, 1), got {power}", param_hint="--power")
    if mde is not None and not (math.isfinite(mde) and mde > 0):
        raise PlanningError(f"--mde must be > 0, got {mde}", param_hint="--mde")
    if arrival_rate is not None and not (math.isfinite(arrival_rate) and arrival_rate > 0):
        raise PlanningError(
            f"--arrival-rate must be > 0, got {arrival_rate}", param_hint="--arrival-rate"
        )


def validate_options(options: PlanOptions, limits: PlanLimits | None = None) -> None:
    """The same checks as :func:`validate_plan_inputs`, over parsed options.

    Every entry runs it, so a caller that builds :class:`PlanOptions` itself (an
    MCP door) cannot hand the solver a power of 2 — which ``brentq`` answers
    with an untyped error — or a negative arrival rate, which would plan
    silently with a negative runtime.
    """
    _check_ranges(
        alpha=options.alpha,
        power=options.power,
        mde=options.mde,
        arrival_rate=options.arrival_rate,
    )
    if options.from_history is not None:
        _validate_history_interval(options.from_history, limits)
    share = options.traffic_share
    if share is not None and not (math.isfinite(share) and 0.0 < share <= 1.0):
        raise PlanningError(
            f"--traffic-share must be in (0, 1], got {share}", param_hint="--traffic-share"
        )
    if options.audience is not None and options.from_history is None:
        raise PlanningError(
            "--audience reads the audience's history: pass --from-history <days> with it",
            param_hint="--audience",
        )
    if options.forecast is not None and options.arrival_rate is not None:
        raise PlanningError(
            "--arrival-rate is a per-day forecast already: give one traffic figure, " "not both",
            param_hint="--arrival-rate",
        )
    if options.history_until is not None:
        if options.from_history is None:
            raise PlanningError(
                "--history-until says where the history window ends: pass "
                "--from-history <days> with it",
                param_hint="--history-until",
            )
        _check_history_until(options.history_until)


def _check_history_until(until: date) -> None:
    """A window end is a calendar day (whether it has passed is the anchor's check)."""
    if isinstance(until, datetime) or not isinstance(until, date):
        raise PlanningError(
            f"--history-until must be a calendar day, got {until!r}",
            param_hint="--history-until",
        )


def resolved_correction(experiment: ExperimentConfig, project: ProjectConfig) -> str:
    """The scheme actually in force — the experiment's, else the project's."""
    return (
        experiment.correction
        if experiment.correction is not None
        else project.statistics.correction
    )


@dataclass(frozen=True)
class ExperimentPlan:
    """One experiment's plan: the levels, the look schedule, every comparison.

    ``comparisons`` are the :class:`ComparisonPlan` lines ``abk plan`` prints,
    in config order (refusals included — a skipped comparison is a result,
    with its reason). ``warnings`` are the experiment-level ones the printer
    puts under the header (:func:`plan_warnings`).
    """

    experiment: ExperimentConfig
    alphas: TwoTierAlphas
    correction: str
    power: float
    looks: int
    rows_per_refresh: int
    horizon_days: float
    comparisons: tuple[ComparisonPlan, ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """The JSON shape (``abk plan --json``, the MCP plan tools).

        Every number is a plain ``float``/``int``, ``None``, or the string
        ``"inf"``/``"-inf"``. ``"inf"`` marks a target that is unreachable at
        this baseline (``required_n``, ``achievable_mde``,
        ``days_to_required_n``); JSON has no infinity, and ``null`` already
        means "not computed". ``"-inf"`` is the same, signed, for an effect on a
        negative baseline.

        Units: ``required_n`` is per CONTROL arm (the solve's own unit, as the
        tree prints "/arm"); ``required_n_total`` is every arm together at the
        declared split; ``start`` and ``horizon`` are UTC instants (``Z``), the
        window being ``[start, horizon)``; ``timezone`` says how the experiment
        reads its calendar days. A baseline's ``source`` is a human label, not a
        timestamp field.
        """
        experiment = self.experiment
        alphas = self.alphas
        return {
            "experiment": experiment.name,
            "alpha": {
                "raw": _json_num(alphas.alpha),
                "main": _json_num(alphas.main),
                "secondary": _json_num(alphas.secondary),
                "guardrail": _json_num(alphas.guardrail),
                "correction": self.correction,
                "read_time": self.correction in READ_TIME_CORRECTIONS,
                "contrasts": alphas.contrasts,
                "groups": alphas.groups_count,
            },
            "power": _json_num(self.power),
            "control": experiment.control,
            "variants": list(experiment.assignment.variants),
            "expected_split": dict(experiment.assignment.expected_split),
            "timezone": experiment.timezone,
            "start": _utc_iso(experiment.start_instant()),
            "horizon": _utc_iso(experiment.horizon_instant()),
            "horizon_days": _json_num(self.horizon_days),
            "cadence": [
                {"every_seconds": every, "until_seconds": until}
                for every, until in experiment.cadence_segments()
            ],
            "looks": self.looks,
            "rows_per_refresh": self.rows_per_refresh,
            "sequential": bool(experiment.sequential.enabled),
            "comparisons": [
                comparison_plan_dict(plan, self.horizon_days) for plan in self.comparisons
            ],
            "warnings": list(self.warnings),
        }


def comparison_plan_dict(plan: ComparisonPlan, horizon_days: float | None = None) -> dict[str, Any]:
    """One :class:`ComparisonPlan` as JSON (see :meth:`ExperimentPlan.to_dict`).

    ``powered_at_baseline_n`` is the tree's ✓/✗: whether the sample the
    BASELINE was measured on already reaches required-N. That is the question
    for a running experiment. For a plan, ``fits_horizon`` is the one to read:
    whether the arrival rate collects the binding contrast's required-N before
    the horizon (``None`` without a rate or a target).
    """
    out: dict[str, Any] = {
        "metric": plan.metric,
        "method": plan.method_name,
        "role": plan.role,
        "refused": plan.refused,
        "kind": plan.kind,
        "test_type": plan.test_type,
        "alpha": _json_num(plan.alpha),
        "power": _json_num(plan.power),
        "target_mde": _json_num(plan.target_mde),
        "plan_ratio": _json_num(plan.plan_ratio),
        "baseline": None,
        "sizing": None,
        "powered_at_baseline_n": None,
        "required_n_control": None,
        "required_n_total": None,
        "fits_horizon": None,
        "people_needed": None,
        "people_short": None,
        "contrasts": [],
        "runtime": None,
        "notes": list(plan.notes),
    }
    b = plan.baseline
    if b is not None:
        out["baseline"] = {
            "kind": b.kind,
            "value": _json_num(b.baseline),
            "n": _json_num(b.n),
            "n_other": _json_num(b.n_other),
            "std": _json_num(b.std),
            "corr": _json_num(b.corr_coef),
            "corr_used": _json_num(b.usable_corr),
            "source": b.source,
        }
    if plan.result is not None:
        out["sizing"] = _sizing_dict(plan.result)
        out["powered_at_baseline_n"] = is_powered(plan)
        needed = _binding_required_n(plan)
        if needed is not None:
            ratios = [plan.plan_ratio, *(c.plan_ratio for c in plan.contrasts)]
            out["required_n_control"] = _json_num(needed)
            out["required_n_total"] = _json_num(
                needed * (1.0 + sum(ratios)) if math.isfinite(needed) else needed
            )
            days = _days_for(plan, needed)
            if days is not None and horizon_days is not None:
                out["fits_horizon"] = bool(days <= horizon_days)
            arrival = plan.runtime.arrival if plan.runtime is not None else None
            if arrival is not None and arrival.supply is not None:
                # A batch forecast: "enough people?" in PEOPLE who must come, the
                # unit the forecast was stated in (all arms, before the share).
                people = arrival.people_for(needed)
                out["people_needed"] = _json_num(people)
                if people is not None:
                    out["people_short"] = _json_num(max(0.0, people - arrival.supply))
        out["contrasts"] = [
            {
                "pair": list(contrast.pair),
                "plan_ratio": _json_num(contrast.plan_ratio),
                "required_n": _json_num(contrast.result.required_n),
                "powered": contrast_powered(plan, contrast),
            }
            for contrast in plan.contrasts
        ]
    rt = plan.runtime
    if rt is not None:
        out["runtime"] = {
            "rate_control_per_day": _json_num(rt.rate_control_per_day),
            "rate_source": rt.rate_source,
            "days_to_required_n": _json_num(rt.days_to_required_n),
            "horizon_days": _json_num(rt.horizon_days),
            "maturity_days": rt.maturity_days,
            "asn": (
                None
                if rt.asn is None
                else {
                    "n_at_target": _json_num(rt.asn.asn_n_h1),
                    "days_at_target": _json_num(rt.asn.asn_days_h1),
                    "p_win_by_horizon": _json_num(rt.asn.prob_win_by_horizon),
                    "n_at_null": _json_num(rt.asn.asn_n_h0),
                    "days_at_null": _json_num(rt.asn.asn_days_h0),
                    "horizon_n": _json_num(rt.asn.horizon_n),
                }
            ),
            "asn_note": rt.asn_note,
            "asn_below_required": rt.asn_below_required,
            "inflow": (
                None
                if rt.arrival is None
                else {
                    "cumulative_control": [_json_num(v) for v in rt.arrival.cumulative],
                    "tail_rate_control": _json_num(rt.arrival.tail_rate),
                    "supply": _json_num(rt.arrival.supply),
                    "source": rt.arrival.source,
                }
            ),
        }
    return out


def _maturity_days(metrics_by_name, metric: str) -> int:
    """The metric's declared ``maturity_days`` (0 when it declares none)."""
    config = (metrics_by_name or {}).get(metric)
    return int(getattr(config, "maturity_days", None) or 0)


def _days_for(plan: ComparisonPlan, needed: float) -> float | None:
    """Days to *needed* control units: the measured inflow when there is one, else N/rate."""
    rt = plan.runtime
    if rt is None:
        return None
    if rt.arrival is not None:
        days = rt.arrival.days_for(needed)
    else:
        rate = rt.rate_control_per_day
        if rate is None or rate <= 0:
            return None
        days = needed / rate
    if days is None:
        return None
    # the metric's maturity: the last person needed must also be measured
    return days + rt.maturity_days if math.isfinite(days) else days


def _binding_required_n(plan: ComparisonPlan) -> float | None:
    """The control-arm N every declared vs-control contrast needs (the max)."""
    assert plan.result is not None
    values = [plan.result.required_n, *(c.result.required_n for c in plan.contrasts)]
    known = [float(v) for v in values if v is not None]
    return max(known) if known else None


def tradeoff_curve(plan: ComparisonPlan, mdes: Sequence[float]) -> list[dict[str, Any]]:
    """Run time against the smallest change worth catching, for one plan line.

    The web's plan page draws this curve and moves its slider along it, so a
    person sees the trade-off instead of one number per request. Each point is
    the SAME solve the line itself made (``size_comparison`` on the line's
    baseline, alpha, power and every declared contrast's ratio — the binding
    one wins, as in ``required_n_control``) at another target; only the target
    differs, so the history is read once. ``days`` reads the line's own measured
    inflow (an audience plan) or divides by its arrival rate, and is ``None``
    without either. An unreachable target is ``"inf"``.
    """
    if plan.refused or plan.baseline is None or plan.result is None:
        return []
    if plan.test_type is None or plan.alpha is None or plan.power is None:
        return []
    ratios = [plan.plan_ratio, *(c.plan_ratio for c in plan.contrasts)]
    points: list[dict[str, Any]] = []
    for mde in mdes:
        needs = [
            size_comparison(
                plan.baseline,
                test_type=plan.test_type,
                alpha=plan.alpha,
                power=plan.power,
                target_mde=mde,
                plan_ratio=ratio,
            ).required_n
            for ratio in ratios
        ]
        known = [float(v) for v in needs if v is not None]
        if not known:
            continue
        needed = max(known)
        finite = math.isfinite(needed)
        if not finite:
            days: Any = "inf"
        else:
            reached = _days_for(plan, needed)
            days = None if reached is None else _json_num(reached)
        point = {
            "mde": _json_num(mde),
            "required_n_control": _json_num(needed),
            "required_n_total": _json_num(needed * (1.0 + sum(ratios)) if finite else needed),
            "days": days,
        }
        arrival = plan.runtime.arrival if plan.runtime is not None else None
        if arrival is not None and arrival.supply is not None:
            # a batch forecast: the people who must come at this target, so a
            # slider can say "enough" or "N more" without asking again
            point["people_needed"] = _json_num(arrival.people_for(needed))
        points.append(point)
    return points


def _sizing_dict(result: SizingResult) -> dict[str, Any]:
    return {
        "required_n": _json_num(result.required_n),
        "achievable_mde": _json_num(result.achievable_mde),
        "achieved_power": _json_num(result.achieved_power),
    }


def _json_num(value: Any) -> Any:
    if value is None:
        return None
    number = float(value)
    if math.isnan(number):
        return None
    if math.isinf(number):
        return "inf" if number > 0 else "-inf"
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    return number


def _utc_iso(value: Any) -> str:
    """A naive-UTC instant as ISO-8601 with ``Z`` — every door's time frame."""
    return value.isoformat() + "Z"


def contrast_powered(plan: ComparisonPlan, contrast: ContrastSizing) -> bool | None:
    """``is_powered`` for one contrast: its own required-N against the sample.

    The headline's ✓/✗ says nothing about a contrast on a sixth of the traffic,
    and printing that contrast's required-N with no flag beside it reads as fine.
    """
    if plan.baseline is None or contrast.result.required_n is None:
        return None
    required = contrast.result.required_n
    if not math.isfinite(required):
        return False
    return plan.baseline.n >= required


def plan_warnings(experiment: ExperimentConfig, project: ProjectConfig, looks: int) -> list[str]:
    """The experiment-level warnings ``abk plan`` prints under its header."""
    warnings: list[str] = []
    variants = experiment.assignment.variants
    if len(variants) > 2 and experiment.contrasts != "vs_control":
        # m14 DEC-5(b) replaced the "one contrast only" warning with real
        # per-contrast numbers on each plan line. What remains unsized is the
        # treatment-vs-treatment half of an `all_pairs` family: sizing needs the
        # BASELINE arm's moments and a pre-launch plan has none per treatment.
        # They are in the family — `pairs_phrase` already divides alpha by them
        # — so the omission is stated rather than left to be inferred.
        pairs = len(experiment.contrast_pairs()) - (len(variants) - 1)
        warnings.append(
            f"{pairs} treatment-vs-treatment contrast{'s' if pairs != 1 else ''} "
            f"{'share' if pairs != 1 else 'shares'} the same α but "
            f"{'are' if pairs != 1 else 'is'} not sized — a pre-launch baseline "
            "exists for the control arm only (set contrasts: vs_control to drop them)"
        )
    warn_looks = project.limits.warn_looks
    if looks > warn_looks and not experiment.sequential.enabled:
        warnings.append(
            f"{looks} looks > warn_looks={warn_looks} without sequential.enabled — "
            "peeking inflates the false-positive rate (enable sequential or coarsen cadence)"
        )
    # (a grid over max_looks never reaches here — the grid factory fails fast)
    return warnings


def preflight(
    experiment: ExperimentConfig,
    *,
    project: ProjectConfig,
    options: PlanOptions,
    limits: PlanLimits | None = None,
) -> tuple[list[Any], Any]:
    """Every refusal of a REQUEST that needs no warehouse; ``(comparisons, grid)``.

    Run before a connection is opened (``abk plan`` does), so an unknown
    ``--metric`` or a grid over ``max_looks`` is refused without one — and is
    reported as the request's fault even when the warehouse is down.
    """
    validate_options(options, limits)
    comparisons = experiment.comparisons
    if options.metric is not None:
        comparisons = [c for c in comparisons if c.metric == options.metric]
        if not comparisons:
            configured = ", ".join(c.metric for c in experiment.comparisons)
            raise PlanningError(
                f"--metric '{options.metric}' is not a comparison of '{experiment.name}' "
                f"(have: {configured})"
            )
    cap = None if limits is None else limits.max_comparisons
    if cap is not None and len(comparisons) > cap:
        raise PlanningError(
            f"{experiment.name}: {len(comparisons)} comparisons is more than this server's "
            f"limit of {cap} per plan — refused, not truncated; plan one metric at a time"
        )

    # look-count + cost shape from the one shared enumeration (§6.4). Bound it by
    # max_looks like the run planner so a pathological sub-day grid fails fast instead of
    # OOM-enumerating in this read-only command (plan skips the config-lint that would
    # otherwise catch it — M5 exit-gate round-1 finding).
    try:
        grid = experiment.grid(limit=project.limits.max_looks)
    except GridLimitExceeded as exc:
        raise PlanningError(
            f"{experiment.name}: planned looks exceed max_looks="
            f"{project.limits.max_looks} — coarsen the cadence or raise the limit ({exc})"
        ) from exc
    looks_cap = None if limits is None else limits.max_looks
    if looks_cap is not None and len(grid) > looks_cap:
        raise PlanningError(
            f"{experiment.name}: {len(grid)} planned looks is more than this server's limit "
            f"of {looks_cap} — refused, not thinned (fewer looks is a different design)"
        )
    return list(comparisons), grid


def plan_experiment(
    experiment: ExperimentConfig,
    *,
    project: ProjectConfig,
    project_root: Path,
    metrics_by_name: Mapping[str, Any],
    manager: Any,
    options: PlanOptions = PlanOptions(),
    limits: PlanLimits | None = None,
    history: Any = None,
    audiences_by_name: Mapping[str, Any] | None = None,
) -> ExperimentPlan:
    """Plan one experiment (m5 WP6, m6 WP-A, m14 DEC-5(b); m17 APP-2 as an API).

    The body is ``abk plan``'s, moved. Per comparison it reads the latest
    persisted per-arm moments from ``_ab_results`` (a baseline override or a
    ``from_history`` render supplies them for a greenfield experiment) and
    reports required-N / achievable-MDE / achieved-power at the effective
    two-tier alpha, plus the runtime and, for a sequential design, the ASN.

    *manager* is the caller's: this function reads through it and never closes
    it. *history* lets a caller that already read the ``from_history`` window
    (the draft planner derives its traffic from it) reuse that read. Raises
    :class:`PlanningError` for a refusal of the REQUEST (an unknown
    metric filter, a grid over ``max_looks``, a malformed override). A
    comparison that cannot be sized is not an error: it is a
    :class:`ComparisonPlan` with ``refused`` set.
    """
    from abkit.database.internal_tables import InternalTablesManager

    comparisons, grid = preflight(experiment, project=project, options=options, limits=limits)
    power = options.power if options.power is not None else project.statistics.power
    # honour --alpha without mutating the config: re-resolve the two-tier scheme off a
    # copy with the overridden experiment-level alpha, so the correction still divides it.
    exp_for_alpha = (
        experiment.model_copy(update={"alpha": options.alpha})
        if options.alpha is not None
        else experiment
    )
    alphas = effective_alphas(exp_for_alpha, project)
    looks = len(grid)
    # the DECLARED contrast set, not C(g,2): under `contrasts: vs_control` the
    # pipeline writes g−1 pair rows per look, and this estimate is the number an
    # operator sizes storage on (m13 STAT-1b)
    pairs = len(experiment.contrast_pairs())
    rows_per_refresh = looks * pairs * len(experiment.comparisons)

    # WP-A: the shared look schedule (cumulative days since the pinned left edge) and
    # planned horizon length — the ASN process and days-to-N both live on this axis.
    look_days = [(c.end_ts - grid.start_ts).total_seconds() / 86400.0 for c in grid.cutoffs]
    horizon_days = (grid.horizon_ts - grid.start_ts).total_seconds() / 86400.0

    plans: list[ComparisonPlan] = []
    tables = InternalTablesManager(manager)
    has_results = tables.results_table_exists()
    if history is None and options.from_history is not None:
        audience = resolve_audience(experiment, options.audience, audiences_by_name)
        history = history_reader(
            experiment,
            metrics_by_name,
            project_root,
            manager,
            grid,
            options.from_history,
            audience=audience,
            expose_errors=limits is None or limits.expose_errors,
            until=options.history_until,
        )
    forecast = options.forecast
    saved = getattr(experiment, "forecast", None)
    if (
        forecast is not None
        and forecast.share is None
        and saved is not None
        and saved.share is not None
    ):
        # A restated forecast keeps the share saved with the experiment's own:
        # restating the number of people says nothing about how many see it.
        forecast = forecast.model_copy(update={"share": saved.share})
    if forecast is None and options.arrival_rate is None and options.from_history is not None:
        # The experiment's own forecast is a PRE-LAUNCH default, like its
        # `audience:` — consulted by a history plan, never in place of a
        # running experiment's measured cohort.
        forecast = getattr(experiment, "forecast", None)
    arrival = None
    rate_control: float | None
    if hasattr(history, "inflow"):
        # An audience's inflow is read whatever states the traffic: it is the
        # traffic when nothing else does, and the denominator of each metric's
        # coverage when a forecast or a typed rate does (they count entrants).
        try:
            history.inflow()
        except Exception as exc:  # the audience SQL, not abkit: a refusal, never a 500
            detail = (
                str(exc)
                if limits is None or limits.expose_errors
                else f"{type(exc).__name__} (details withheld by this server)"
            )
            raise PlanningError(
                f"the inflow of {history.label} could not be read: {detail}",
                param_hint="--audience",
            ) from exc
    if forecast is not None:
        arrival, rate_control, rate_source = _forecast_traffic(
            experiment,
            forecast,
            # an explicit share wins; else the one saved with the forecast
            options.traffic_share if options.traffic_share is not None else forecast.share,
            tables,
            manager,
            project_root,
            grid,
        )
    elif options.arrival_rate is not None:
        rate = options.arrival_rate
        label = options.arrival_rate_source
        if options.traffic_share is not None:
            rate *= options.traffic_share
            label = (
                f"{label or f'--arrival-rate {options.arrival_rate:g}/day'} × "
                f"{options.traffic_share:.0%} reached"
            )
        rate_control, rate_source = resolve_arrival_rate(
            experiment, rate, tables, manager, project_root, grid, source_label=label
        )
    elif hasattr(history, "arrival_curve"):
        # An audience plan's traffic is the audience's measured inflow (read
        # above) — not the assignment, which for a planned experiment does not
        # exist yet.
        arrival = history.arrival_curve(_control_share(experiment), options.traffic_share or 1.0)
    stated = forecast is not None or options.arrival_rate is not None
    if not stated and arrival is not None:
        rate_control, rate_source = arrival.mean_rate, arrival.source
    elif not stated and options.traffic_share is not None:
        # Without an audience or a forecast the rate is the experiment's own
        # cohort — already the people it reaches — so a share would change nothing.
        raise PlanningError(
            f"--traffic-share scales an audience's inflow or a forecast, and "
            f"'{experiment.name}' is planned on neither: name an audience with "
            "--audience (and --from-history), or state the traffic",
            param_hint="--traffic-share",
        )
    elif not stated:
        rate_control, rate_source = resolve_arrival_rate(
            experiment,
            options.arrival_rate,
            tables,
            manager,
            project_root,
            grid,
            source_label=options.arrival_rate_source,
        )
    for comparison in comparisons:
        plans.append(
            plan_comparison(
                experiment,
                comparison,
                alphas,
                power,
                options.mde,
                options.baselines.get(comparison.metric),
                tables if has_results else None,
                rate_control,
                rate_source,
                look_days,
                horizon_days,
                history,
                arrival,
                maturity_days=_maturity_days(metrics_by_name, comparison.metric),
            )
        )

    return ExperimentPlan(
        experiment=experiment,
        alphas=alphas,
        correction=resolved_correction(experiment, project),
        power=power,
        looks=looks,
        rows_per_refresh=rows_per_refresh,
        horizon_days=horizon_days,
        comparisons=tuple(plans),
        warnings=tuple(plan_warnings(experiment, project, looks)),
    )


def resolve_arrival_rate(
    experiment,
    override: float | None,
    tables,
    manager,
    project_root,
    grid,
    *,
    source_label: str | None = None,
) -> tuple[float | None, str]:
    """Control-arm units/day for the runtime/ASN axis (WP-A), or ``(None, reason)``.

    ``--arrival-rate`` is total traffic across all arms → split to the control arm by the
    normalized ``expected_split`` (so it lines up with required-N, which is per control
    arm). Absent an override the rate is derived read-only from the cohort source: the
    persisted ``_ab_exposures`` copy under ``assignment.cohort_copy.enabled``, otherwise
    (the m8 WP4 no-copy default) a fresh in-memory snapshot of the live assignment
    source — re-executed at invocation time, the documented cost/freshness tradeoff.
    An empty cohort or a backfilled cohort spanning ~one instant yields no rate —
    runtime is then SKIPPED with a reason, never guessed.
    """
    variants = experiment.assignment.variants
    control = experiment.control
    control_share = _control_share(experiment)

    if override is not None:
        label = source_label if source_label is not None else f"--arrival-rate {override:g}/day"
        return (override * control_share, f"{label} → {control_share:.0%} control")
    if experiment.assignment.is_unfilled:
        # A draft's assignment is a placeholder (m17 D6): rendering it would run
        # a comment as SQL. The draft planner always supplies a rate; this is
        # the backstop for a caller that did not.
        raise PlanningError(
            f"{experiment.name}: the assignment is still the draft placeholder, so no "
            "arrival rate can be derived from it — pass a traffic figure"
        )

    if experiment.assignment.cohort_copy.enabled:
        # copy mode: the persisted-table derivation, unchanged
        if not tables.exposures_table_exists():
            return None, "no _ab_exposures yet — pass --arrival-rate <units/day>"
        arrivals = tables.get_arrival_rate(experiment.name, list(variants))
        if arrivals is None:
            # get_arrival_rate returns None for BOTH an empty cohort and a one-instant
            # window; disambiguate so the skip reason is truthful (a never-run experiment
            # in a project where OTHER experiments have run reaches here with zero rows).
            if tables.count_exposures(experiment.name) == 0:
                return (
                    None,
                    "no exposures for this experiment yet — pass --arrival-rate <units/day>",
                )
            return (
                None,
                "arrival rate underivable (exposures span ~one instant) — pass --arrival-rate",
            )
        rates, window_days = arrivals
        source = f"_ab_exposures over {window_days:.1f} observed days"
    else:
        # direct mode (m8 WP4): snapshot the live source; the SAME rate arithmetic
        # through core.exposure_counting — the two modes can never drift. A genuine
        # contract violation (missing columns, cross-variant) still fails the plan
        # loudly; only the not-yet-launched empty source politely skips.
        from abkit.core.exposure_counting import arrival_rate as shared_arrival_rate
        from abkit.core.exposure_counting import bucket_timestamps
        from abkit.loaders.exposure_source import (
            EmptyCohortError,
            render_assignment_sql,
            validate_and_snapshot,
        )

        try:
            rendered = render_assignment_sql(manager, experiment, project_root, grid)
            snapshot = validate_and_snapshot(manager, experiment, rendered)
        except EmptyCohortError:
            return (
                None,
                "assignment source returned no rows yet — pass --arrival-rate <units/day>",
            )
        per_variant = bucket_timestamps(
            ((variant, ts) for variant, ts, _ in snapshot.by_unit.values()), list(variants)
        )
        arrivals = shared_arrival_rate(per_variant, list(variants))
        if arrivals is None:
            return (
                None,
                "arrival rate underivable (exposures span ~one instant) — pass --arrival-rate",
            )
        rates, window_days = arrivals
        source = f"assignment source over {window_days:.1f} observed days"

    rate_control = rates.get(control, 0.0)
    if rate_control <= 0.0:
        return None, "no control-arm exposures — pass --arrival-rate <units/day>"
    return rate_control, source


def _forecast_traffic(
    experiment,
    forecast: TrafficForecast,
    share: float | None,
    tables,
    manager,
    project_root,
    grid,
) -> tuple[ArrivalCurve | None, float | None, str]:
    """The traffic a forecast states: ``(curve, control rate, source)``.

    A steady ``per_day`` is the ``--arrival-rate`` path with its own words. A
    ``total`` over ``days`` is a BATCH: a curve that stops when the batch does,
    carrying the supply, so the plan can answer "enough people?" instead of
    extrapolating a flow that will not continue.
    """
    reach = 1.0 if share is None else share
    reached = "" if reach == 1.0 else f", {reach:.0%} of them reached"
    if forecast.total is None:
        assert forecast.per_day is not None  # the model's one-shape rule
        rate_control, source = resolve_arrival_rate(
            experiment,
            forecast.per_day * reach,
            tables,
            manager,
            project_root,
            grid,
            source_label=forecast.describe() + reached,
        )
        return None, rate_control, source
    assert forecast.days is not None
    control_share = _control_share(experiment)
    curve = ArrivalCurve.batch(
        forecast.total,
        forecast.days,
        control_share * reach,
        f"{forecast.describe()}{reached} → {control_share:.0%} control",
    )
    return curve, curve.mean_rate, curve.source


@dataclass(frozen=True)
class _WindowEnd:
    """What a history read anchors its window on, when that is not the start."""

    start_ts: datetime


def _history_anchor(experiment, grid, until: date | None) -> Any:
    """The grid, or the local midnight that opens *until* ("Numbers from")."""
    if until is None:
        return grid
    end = tz_midnight_utc(until, ZoneInfo(experiment.timezone))
    # The window closes at local midnight in the EXPERIMENT's zone, so "has it
    # passed" is asked there: a UTC "today" would let a western zone read a day
    # still in progress, and refuse an eastern zone's finished one.
    if end > datetime.now(timezone.utc).replace(tzinfo=None):
        raise PlanningError(
            f"--history-until {until.isoformat()} is in the future in "
            f"{experiment.timezone} — the window it ends would read hours that have "
            "not happened (its last day ends at that day's local midnight)",
            param_hint="--history-until",
        )
    return _WindowEnd(end)


def _control_share(experiment) -> float:
    """The control arm's normalized share of ``expected_split`` (even when silent)."""
    variants = experiment.assignment.variants
    split = experiment.assignment.expected_split
    total_weight = sum(split.values()) or float(len(variants))
    share = (split.get(experiment.control, 0.0) or 0.0) / total_weight
    return share if share > 0.0 else 1.0 / len(variants)


def resolve_audience(
    experiment, requested: str | None, audiences_by_name: Mapping[str, Any] | None
) -> Any:
    """The audience a history read uses, or ``None`` for the population.

    *requested* wins (``"all"`` forces the population); otherwise the
    experiment's own ``audience:``. A named audience the library lacks is a
    refusal, never a silent fall-back to the population — that would print a
    plan for different people under the name the planner asked for.
    """
    name = requested if requested is not None else getattr(experiment, "audience", None)
    if name is None or name == "all":
        return None
    library = audiences_by_name or {}
    if name not in library:
        known = ", ".join(sorted(library)) or "none"
        raise PlanningError(
            f"audience '{name}' is not in the project's audiences/ (known: {known})",
            param_hint="--audience",
        )
    return library[name]


def history_reader(
    experiment,
    metrics_by_name,
    project_root,
    manager,
    grid,
    interval: str,
    *,
    audience: Any = None,
    expose_errors: bool = True,
    until: date | None = None,
) -> Any:
    """The history read for one plan: the audience's when there is one, else the population's.

    *until* moves the window's end off the start (``[until − interval, until)``):
    the numbers of a past campaign, a season, a period before an outage.
    """
    anchor = _history_anchor(experiment, grid, until)
    reader: Any
    if audience is not None:
        from abkit.planning.audience import AudienceBaselines

        reader = AudienceBaselines(
            experiment,
            metrics_by_name,
            audience,
            project_root,
            manager,
            anchor,
            interval,
            expose_errors=expose_errors,
        )
    else:
        reader = _HistoryBaselines(
            experiment,
            metrics_by_name,
            project_root,
            manager,
            anchor,
            interval,
            expose_errors=expose_errors,
        )
    reader.until = until
    return reader


def is_resampling(method_cls: type[BaseMethod]) -> bool:
    """A sample-only method that resamples (it carries a ``seed``): the
    bootstrap family, as opposed to a rank method."""
    return method_cls.requires_samples and any(
        spec.name == "seed" for spec in method_cls.param_specs
    )


def sample_only_refusal(method_cls: type[BaseMethod]) -> str:
    """Why a sample-only method is not sized — worded per family, decided by
    ``requires_samples`` (m15 D3). A resampling method carries a ``seed``; the
    bootstrap sentence is the one the plan golden pins."""
    if is_resampling(method_cls):
        return (
            "resampling method — no closed-form power (measure it with "
            "`abk validate --inject-effect`)"
        )
    return "rank method — no versioned power formula"


def plan_comparison(
    experiment,
    comparison,
    alphas,
    power: float,
    mde: float | None,
    override: Mapping[str, float] | None,
    tables,
    rate_control: float | None = None,
    rate_source: str = "",
    look_days: list[float] | None = None,
    horizon_days: float = 0.0,
    history: Any = None,
    arrival: ArrivalCurve | None = None,
    maturity_days: int = 0,
) -> ComparisonPlan:
    role = (
        "main"
        if comparison.is_main_metric
        else "guardrail" if comparison.is_guardrail else "secondary"
    )
    method_name = comparison.method.name
    method_cls = get_method_class(method_name)

    # honest-refusal dispatch on DECLARATIVE capability (invariant 3), never a name check.
    if method_cls.is_paired:
        return ComparisonPlan(comparison.metric, method_name, role, refused="paired design")
    if method_cls.requires_samples:
        return ComparisonPlan(
            comparison.metric, method_name, role, refused=sample_only_refusal(method_cls)
        )
    if method_cls.input_kind == "ratio":
        return ComparisonPlan(
            comparison.metric,
            method_name,
            role,
            refused="ratio metric — no versioned power formula",
        )

    kind = FRACTION if method_cls.input_kind == "fraction" else SAMPLE
    defaults = {spec.name: spec.default for spec in method_cls.param_specs}
    test_type = str(
        comparison.method.params.get("test_type", defaults.get("test_type", "relative"))
    )
    alpha = comparison_alpha(comparison, alphas)
    target_mde = mde if mde is not None else comparison.min_effect

    # The interval shape is a PARAM (m13 STAT-3), so only the bound instance can
    # answer whether this comparison's CI is symmetric — the class default would
    # answer for a configuration nobody wrote. Bad params are config-lint's to
    # explain; the planner refuses rather than sizing a design that will not run.
    try:
        bound = comparison.method.bind(alpha=alpha)
        asymmetric_ci = bool(bound.asymmetric_ci)
        student_only = bool(bound.student_only_interval)
    except Exception as exc:
        return ComparisonPlan(
            comparison.metric,
            method_name,
            role,
            refused=f"method params rejected ({exc}) — run `abk run --steps validate`",
            kind=kind,
            test_type=test_type,
            alpha=alpha,
        )

    notes: list[str] = []
    if student_only:
        notes.append(
            "sizing reads the normal quantile while this comparison reads a Student-t one "
            "(reference: student) — at a few hundred units an arm the readout's interval is "
            "wider by about (z²+1)/(4·df), so read the MDE as a slight underestimate there"
        )
    elif asymmetric_ci:
        notes.append(
            "sizing uses the normal (Wald) power formula while this comparison's "
            "interval inverts a score-type statistic — the two half-widths differ by "
            "O(z²/N), so read the MDE as the planning figure rather than as the "
            "interval the readout will print"
        )
    moments = _resolve_moments(experiment, comparison, kind, override, tables, notes, history)
    if moments is None:
        refusal = _no_baseline_refusal(comparison, history)
        return ComparisonPlan(
            comparison.metric,
            method_name,
            role,
            refused=refusal,
            kind=kind,
            test_type=test_type,
            alpha=alpha,
            power=power,
            target_mde=target_mde,
        )
    if method_cls.requires_covariate:
        notes.append(_covariate_note(moments))
    # Traffic counts people ENTERING the audience (measured or forecast);
    # required-N counts the ones the metric has rows for — scale one to the other.
    coverage = (
        history.coverage(comparison.metric)
        if rate_control is not None and hasattr(history, "coverage")
        else None
    )
    if coverage is not None and coverage < 1.0:
        with_data = f"{coverage:.0%} of them with {comparison.metric} data"
        if arrival is not None:
            arrival = arrival.scaled(coverage, f"{arrival.source}, {with_data}")
            rate_control, rate_source = arrival.mean_rate, arrival.source
        elif rate_control is not None:
            rate_control, rate_source = rate_control * coverage, f"{rate_source}, {with_data}"
    if maturity_days:
        notes.append(
            f"the run time includes the {maturity_days} day{'s' if maturity_days != 1 else ''} "
            f"{comparison.metric} needs after a person's entry (its maturity_days): the "
            "last person needed must also be measured"
        )
    elif arrival is not None and arrival.supply is not None:
        notes.append(
            f"the forecast's people stop coming after day {arrival.days}: a metric "
            "measured some days after entry (day-7 retention, say) needs those days on "
            "top of the run time — declare maturity_days on the metric to count them"
        )

    plan_ratio = _plan_ratio(experiment)
    result = size_comparison(
        moments,
        test_type=test_type,
        alpha=alpha,
        power=power,
        target_mde=target_mde,
        plan_ratio=plan_ratio,
    )
    # m14 DEC-5(b): every OTHER declared vs-control contrast, sized for real.
    # Only the allocation RATIO differs between them — the baseline is the
    # control's either way — so this is the same solve at a different ratio, not
    # a second model.
    contrasts = tuple(
        ContrastSizing(
            pair=(experiment.control, treatment),
            plan_ratio=ratio,
            result=size_comparison(
                moments,
                test_type=test_type,
                alpha=alpha,
                power=power,
                target_mde=target_mde,
                plan_ratio=ratio,
            ),
        )
        for treatment, ratio in _other_contrast_ratios(experiment)
    )
    runtime = build_runtime(
        experiment,
        method_cls,
        result,
        moments,
        test_type=test_type,
        alpha=alpha,
        target_mde=target_mde,
        plan_ratio=plan_ratio,
        rate_control=rate_control,
        rate_source=rate_source,
        look_days=look_days,
        horizon_days=horizon_days,
        asymmetric_ci=asymmetric_ci,
        arrival=arrival,
        maturity_days=maturity_days,
        student_only=student_only,
    )
    if maturity_days and runtime.asn is not None:
        notes.append(
            "the sequential ASN's days are the days to bring the people; add the "
            f"{maturity_days} maturity days to read a decision off them"
        )
    return ComparisonPlan(
        metric=comparison.metric,
        method_name=method_name,
        role=role,
        kind=kind,
        test_type=test_type,
        alpha=alpha,
        power=power,
        baseline=moments,
        target_mde=target_mde,
        plan_ratio=plan_ratio,
        result=result,
        runtime=runtime,
        contrasts=contrasts,
        notes=notes,
    )


def build_runtime(
    experiment,
    method_cls,
    result,
    moments,
    *,
    test_type: str,
    alpha: float,
    target_mde: float | None,
    plan_ratio: float,
    rate_control: float | None,
    rate_source: str,
    look_days: list[float] | None,
    horizon_days: float,
    asymmetric_ci: bool = False,
    arrival: ArrivalCurve | None = None,
    maturity_days: int = 0,
    student_only: bool = False,
) -> RuntimePlan:
    """Days-to-required-N + the always-valid ASN for one sized comparison (WP-A).

    Without an arrival rate, runtime is SKIPPED (``rate_control_per_day=None``). ASN is
    emitted only for a sequential-eligible method under ``sequential.enabled`` with a
    target MDE; otherwise ``asn_note`` records why it is n/a — never a fixed-horizon N
    dressed up as sequential.
    """
    if rate_control is None:
        return RuntimePlan(None, rate_source, None, horizon_days, None, None)

    days_to_required_n = (
        arrival.days_for(result.required_n)
        if arrival is not None
        else runtime_for(result.required_n, rate_control)
    )
    if days_to_required_n is not None and math.isfinite(days_to_required_n):
        days_to_required_n += maturity_days
    asn: AsnResult | None = None
    asn_note: str | None = None
    if asymmetric_ci and student_only:
        asn_note = "fixed-horizon (Student-t reference — the always-valid mode is refused)"
    elif asymmetric_ci:
        # m13 STAT-3: `abk run` refuses the always-valid mode for an asymmetric
        # interval (config-lint errors on the pair), so printing an ASN here would
        # size a design the pipeline will not run — the "a surface that prints a
        # level must know the scheme" rule, applied to a sequential number.
        asn_note = "fixed-horizon (asymmetric interval — the always-valid mode is refused)"
    elif not method_cls.supports_sequential:
        asn_note = "fixed-horizon (resampling method — not sequential-eligible)"
    elif not experiment.sequential.enabled:
        asn_note = "fixed-horizon design (set sequential.enabled for anytime ASN)"
    elif target_mde is None:
        asn_note = "no target MDE (pass --mde for a sequential ASN)"
    else:
        asn = asn_for(
            moments,
            test_type=test_type,
            target_mde=target_mde,
            alpha=alpha,
            plan_ratio=plan_ratio,
            look_days=look_days or [],
            rate_control_per_day=rate_control,
        )
        if asn is None:
            asn_note = "ASN n/a (degenerate baseline or <2 usable looks)"
    asn_below_required = bool(
        asn is not None
        and result.required_n is not None
        and math.isfinite(result.required_n)
        and asn.asn_n_h1 < result.required_n
    )
    return RuntimePlan(
        rate_control,
        rate_source,
        days_to_required_n,
        horizon_days,
        asn,
        asn_note,
        asn_below_required,
        arrival,
        maturity_days,
    )


def _plan_ratio(experiment) -> float:
    """Forward-looking treatment:control allocation from ``expected_split`` (defaults 1.0)."""
    return _ratio_for(experiment, experiment.treatments[0])


def _ratio_for(experiment, treatment: str) -> float:
    """One arm's treatment:control allocation (1.0 when the split is silent)."""
    split = experiment.assignment.expected_split
    control = split.get(experiment.control)
    share = split.get(treatment)
    if control and share and control > 0:
        return share / control
    return 1.0


def _other_contrast_ratios(experiment) -> list[tuple[str, float]]:
    """The declared vs-control contrasts BEYOND the one already sized.

    Derived by FILTERING ``contrast_pairs()`` rather than re-enumerating
    ``treatments[1:]``: the STAT-1b gate forbids only ``combinations``, so a
    second hand-rolled enumeration of the declared family would be an
    unrecorded exemption — and this one has to agree with the factory under
    both ``contrasts`` values forever, not just today.

    Treatment-vs-treatment pairs (declared under `contrasts: all_pairs`) are
    deliberately absent: sizing needs the BASELINE arm's moments, and a
    pre-launch plan has none per treatment — the population render behind
    `--from-history` is cohort-blind by construction. They share the family's
    alpha, which `pairs_phrase` already states, and the plan says so rather than
    inventing a baseline for them.
    """
    control = experiment.control
    first = experiment.treatments[0]
    return [
        (treatment, _ratio_for(experiment, treatment))
        for baseline, treatment in experiment.contrast_pairs()
        if baseline == control and treatment != first
    ]


class _HistoryBaselines:
    """`--from-history`: population moments from the N whole days before the start.

    Sizing needs per-unit moments, and before PLAN-2 they came only from a previous
    ``abk run`` of this same experiment or a hand-typed ``--baseline`` — so the
    pre-launch case, the one planning is actually for, read ``SKIPPED: no baseline``.

    The read is deliberately POPULATION-wide: an experiment that has not launched has
    no cohort to join, so the render measures everything the metric SQL yields over
    ``[tz-midnight(start − interval), tz-midnight(start))``. That is a strictly better
    input than a guess and strictly worse than a pilot run — the plan line says so,
    especially when ``assignment.added_filters`` narrows the real cohort.

    Lazy and cached per metric: a plan touches each metric once, and a comparison that
    refuses (ratio/bootstrap) must not pay for a render it will never use.
    """

    def __init__(
        self,
        experiment: Any,
        metrics_by_name: Mapping[str, Any],
        project_root: Path,
        manager: Any,
        grid: Any,
        interval: str,
        *,
        expose_errors: bool = True,
    ) -> None:
        self._experiment = experiment
        self._metrics_by_name = metrics_by_name
        self._project_root = project_root
        self._manager = manager
        self._grid = grid
        self.interval = interval
        self._expose_errors = expose_errors
        self._backend: Any = None
        self._cache: dict[tuple[Any, ...], BaselineMoments | None] = {}
        self.failures: dict[str, str] = {}
        #: The per-mille unit sample a metric was read at, when the whole population
        #: did not fit (`HISTORY_SAMPLES`); absent = every unit.
        self.samples: dict[str, int] = {}
        #: DISTINCT units the window yielded, by metric (m17 review #17). Not the
        #: moments' ``n``: for a fraction that is the TRIAL count (Σ nobs), which
        #: over-states traffic by trials-per-unit.
        self.units: dict[str, int] = {}
        #: Where the window ENDS when it is not the start (`PlanOptions.history_until`).
        self.until: Any = None

    @property
    def label(self) -> str:
        suffix = "" if self.until is None else f" to {self.until.isoformat()}"
        return f"history {self.interval}{suffix}"

    @property
    def period(self) -> str:
        """The window in words: before the start, or up to the chosen day."""
        if self.until is None:
            return f"the {self.interval} before the start"
        return f"the {self.interval} before {self.until.isoformat()}"

    def notes_for(self, experiment: Any) -> list[str]:
        return _history_notes(experiment, self)

    def moments(self, comparison: Any, kind: str) -> BaselineMoments | None:
        """Population moments for one comparison, or ``None`` with a recorded reason.

        A render failure refuses THAT comparison (the caller turns it into a SKIPPED
        line naming the reason) rather than failing the command: one unreadable metric
        must not cost the whole plan (the same discipline the row shaper uses).
        """
        metric_name = comparison.metric
        key = (metric_name, comparison.method.name, comparison.method.covariate_lookback)
        if key in self._cache:
            return self._cache[key]
        try:
            moments = self._load(comparison, kind)
        except Exception as exc:  # a render/SQL/shape failure on ONE metric
            self.failures[metric_name] = public_read_failure(exc, expose=self._expose_errors)
            moments = None
        self._cache[key] = moments
        return moments

    def _load(self, comparison: Any, kind: str) -> BaselineMoments | None:
        """The metric's moments, AGGREGATED IN THE WAREHOUSE (one row comes back).

        The read used to pull every unit into this process and sum it here — a
        million rows for one plan, on a server whose memory is sized for reading
        results. The warehouse returns ``COUNT``/``AVG``/``VAR_POP`` (and, for a
        CUPED comparison, the correlation with the pre-period value) instead —
        the audience plan's ``moments_sql``, over the population render.

        When the whole population does not fit the warehouse's limits, the read
        steps down through :data:`HISTORY_SAMPLES`: a hash-chosen share of the
        units, the same units in every subquery of the metric. Moments of a
        random tenth of a million units are as good as the million's for sizing;
        the unit count is scaled back up, and the plan line says it was sampled.
        A data problem (no rows, duplicate rows) is not retried — a sample would
        only repeat it.
        """
        from abkit.compute.recompute_backend import dialect_of
        from abkit.loaders.audience_source import (
            AudienceReadError,
            check_macro_join,
            moments_sql,
            read_moments,
        )
        from abkit.loaders.exposure_source import build_population_backend
        from abkit.stats import SufficientStats

        metric = self._metrics_by_name.get(comparison.metric)
        if metric is None:
            raise ValueError(f"metric '{comparison.metric}' is not in the library")
        if self._backend is None:
            self._backend = build_population_backend(self._manager, self._experiment)
        backend = self._backend
        window = backend.preperiod_window(self.interval, self._grid)
        metric_sql = metric.get_query_text(self._project_root)
        wants_covariate = (
            kind != FRACTION and get_method_class(comparison.method.name).requires_covariate
        )
        lookback = comparison.method.covariate_lookback
        roles = metric.columns.role_map()
        if not wants_covariate:
            roles.pop("covariate", None)
        read_kind = "fraction" if kind == FRACTION else "sample"
        first_error: Exception | None = None
        read = None
        sample: int | None = None
        for sample in HISTORY_SAMPLES:
            rendered = backend.render_population(metric_sql, window, unit_sample=sample)
            check_macro_join(rendered, metric.name)
            covariate_sql = None
            if wants_covariate and lookback is not None and metric.columns.covariate is None:
                pre = backend.preperiod_window(lookback, window)
                covariate_sql = backend.render_population_preperiod(
                    metric_sql, pre, unit_sample=sample
                )
            sql = moments_sql(
                rendered_metric_sql=rendered,
                unit_col=metric.unit_key or self._experiment.unit_key,
                kind=read_kind,
                columns=roles,
                dialect=dialect_of(self._manager),
                covariate_sql=covariate_sql,
            )
            try:
                read = read_moments(
                    self._manager,
                    sql,
                    kind=read_kind,
                    metric_name=metric.name,
                    empty="the history window returned no rows",
                )
            except AudienceReadError:
                raise
            except Exception as exc:  # the warehouse refused this size: try fewer units
                first_error = first_error or exc
                continue
            break
        if read is None:
            assert first_error is not None
            raise first_error
        scale = 1.0 if sample is None else 1000.0 / sample
        self.units[metric.name] = int(round(read.units * scale))
        if sample is not None:
            self.samples[metric.name] = sample
        source = f"{self.label} @ {self._experiment.name}"
        if kind == FRACTION:
            if not read.trials:
                raise ValueError("the history window returned no rows")
            prop = (read.successes or 0.0) / read.trials
            trials = read.trials * scale
            return BaselineMoments(FRACTION, prop, trials, trials, None, source)
        if read.mean is None or read.var_pop is None or read.n < 2 or not read.var_pop > 0:
            raise ValueError(f"the history window yielded {int(read.n)} unit(s) with no spread")
        # The pipeline's container convention (SufficientStats.from_sample's shape):
        # m2 = population variance × n, the std then follows its own ddof rule.
        stats = SufficientStats(n=int(read.n), mean=read.mean, m2=read.var_pop * read.n)
        n = float(stats.sample_size) * scale
        return BaselineMoments(
            SAMPLE,
            stats.mean,
            n,
            n,
            stats.std,
            source,
            read.corr if wants_covariate else None,
        )


#: The unit samples (per mille) a history read steps down through when the whole
#: population does not fit the warehouse's limits: every unit, a tenth, a hundredth.
HISTORY_SAMPLES: tuple[int | None, ...] = (None, 100, 10)


def public_read_failure(exc: BaseException, *, expose: bool) -> str:
    """A history read's failure in words a door may show.

    A hosted door withholds a driver's text (it can quote SQL or a host), which
    left the web saying "no data" for a read the warehouse REFUSED. The two
    refusals a plan meets are named in fixed words that quote nothing: the
    query's memory limit, and its time limit.
    """
    text = str(exc)
    lowered = text.lower()
    if "memory limit" in lowered or "memory_limit_exceeded" in lowered or "code: 241" in lowered:
        reason = "the query needs more memory than the warehouse allows this server"
    elif "timeout" in lowered or "time limit" in lowered or "code: 159" in lowered:
        reason = "the query takes longer than the warehouse allows this server"
    else:
        reason = None
    if expose:
        return text if reason is None else f"{reason} ({text.splitlines()[0][:300]})"
    if reason is not None:
        return reason
    return f"{type(exc).__name__} (details withheld by this server)"


def _history_notes(experiment: Any, history: _HistoryBaselines) -> list[str]:
    """What a population baseline is NOT, said on the line that uses it."""
    notes = [
        f"baseline from {history.period} — POPULATION-wide "
        "(the experiment has no cohort to read yet), so `n` counts everyone the metric "
        "SQL yields, not the units this experiment will enroll"
    ]
    for metric, sample in sorted(history.samples.items()):
        notes.append(
            f"{metric}: read from a {sample / 10:g}% sample of units — the whole "
            "population did not fit the warehouse's limits; the count is scaled back up"
        )
    if experiment.assignment.added_filters:
        notes.append(
            "assignment.added_filters narrows the real cohort, and a population read "
            "cannot apply it — treat this variance as indicative, not as this "
            "experiment's own"
        )
    return notes


def _no_baseline_refusal(comparison: Any, history: Any) -> str:
    """The SKIPPED reason, naming the history render's own failure when there was one."""
    if history is not None and comparison.metric in history.failures:
        return (
            f"no baseline — the {history.label} render failed: "
            f"{history.failures[comparison.metric]}"
        )
    hint = "" if history is not None else ", or pass --from-history <N d>"
    return "no baseline — run `abk run` first, or pass " f"--baseline {comparison.metric}:...{hint}"


def _validate_history_interval(raw: str, limits: PlanLimits | None = None) -> None:
    """`--from-history` is whole days — the grain `covariate_lookback` already uses.

    Over a door's ``max_history_days`` it is REFUSED, never shortened: a shorter
    window is a different baseline, so a clamp would change the number.
    """
    from abkit.core.interval import Interval

    try:
        seconds = Interval(raw).seconds
    except Exception as exc:
        raise PlanningError(
            f"--from-history '{raw}' is not an interval (e.g. 14d, 2w)",
            param_hint="--from-history",
        ) from exc
    if seconds <= 0 or seconds % 86400 != 0:
        raise PlanningError(
            f"--from-history '{raw}' must be a positive WHOLE number of days "
            "(the pre-period window is day-aligned in the experiment timezone)",
            param_hint="--from-history",
        )
    cap = None if limits is None else limits.max_history_days
    if cap is not None and seconds // 86400 > cap:
        raise PlanningError(
            f"--from-history '{raw}' is longer than this server's {cap}-day limit — "
            "ask for a shorter window (it is refused, not shortened: a shorter "
            "window is a different baseline)",
            param_hint="--from-history",
        )


def _resolve_moments(
    experiment,
    comparison,
    kind: str,
    override,
    tables,
    notes: list[str],
    history: Any = None,
) -> BaselineMoments | None:
    if override is not None:
        try:
            moments = moments_from_override(kind, override)
        except ValueError as exc:
            raise PlanningError(str(exc), param_hint="--baseline") from exc
        if (
            moments.corr_coef is not None
            and not get_method_class(comparison.method.name).requires_covariate
        ):
            # Deflating a method that will not run CUPED promises a variance reduction
            # the analysis cannot deliver — refuse where it was typed rather than print
            # an under-stated required-N.
            raise PlanningError(
                f"--baseline {comparison.metric}: 'corr' sizes a covariate method, but "
                f"{comparison.metric} is planned with '{comparison.method.name}' — drop "
                "'corr' or plan a cuped-t-test comparison",
                param_hint="--baseline",
            )
        return moments
    # Precedence (contract step 3): an explicit --baseline wins, then --from-history,
    # then the persisted rows. A hand-typed number is the operator's deliberate
    # statement; a history render is a measurement of the wrong population; a
    # persisted row is this experiment's own cohort and the most specific of all —
    # but it only exists once the experiment has run, which is the case
    # --from-history is for. Whichever wins names itself in the plan line.
    if history is not None:
        from_history = history.moments(comparison, kind)
        if from_history is not None:
            notes.extend(history.notes_for(experiment))
            return from_history
        if comparison.metric in history.failures:
            return None  # the SKIPPED line names the render failure
    if tables is None:
        return None
    return _moments_from_results(experiment, comparison, kind, tables)


def _covariate_note(moments: BaselineMoments) -> str:
    """The one line a CUPED plan states about the variance it was sized on (PLAN-1).

    Every branch names what it used, because "required-N" without its variance basis
    is the number an operator would then plan a launch around. The pre-PLAN-1 note
    said the correlation "is not persisted", which M9 WP1 made false for every row
    written since ``0.4.0``.
    """
    rho = moments.usable_corr
    if rho is None:
        if moments.corr_coef is None:
            # Two different causes, two different fixes: a hand-typed baseline simply
            # omitted `corr=`, while a persisted one predates the 0.4.0 column. Naming
            # the wrong one sends the operator to re-run an experiment that would not
            # have helped (or to look for a flag that would not have applied).
            if moments.source.startswith("--baseline"):
                return (
                    "sized on RAW variance — the --baseline override carries no 'corr', "
                    "so required-N is an upper bound (add corr=<ρ> to size on CUPED)"
                )
            return (
                "sized on RAW variance — no covariate correlation on the baseline row "
                "(rows written before 0.4.0 carry none), so required-N is an upper bound"
            )
        return (
            f"sized on RAW variance — ρ = {moments.corr_coef:.6g} leaves no usable "
            "residual variance (the covariate reproduces the metric), so a deflated "
            "required-N would be rounding noise"
        )
    if rho == 0.0:
        return (
            "sized on RAW variance — the baseline's covariate correlation is ρ = 0, "
            "so CUPED reduces no variance here (this is a measurement, not a missing value)"
        )
    share = 1.0 - rho * rho
    note = (
        f"sized on CUPED-deflated variance (ρ = {rho:.4g}) — required-N is "
        f"{share:.3g}× the raw-variance bound"
    )
    if share < SUSPICIOUS_RESIDUAL_VARIANCE_SHARE:
        # Computable, so we compute it — but a >100× reduction is far more often a
        # covariate derived from the metric than a real one, and this is the number
        # someone sizes a launch on. Say so on the line, do not silently under-size.
        note += (
            f" — that is a {1.0 / share:,.0f}× reduction; check that the covariate is "
            "not derived from the metric"
        )
    return note


def _moments_from_results(experiment, comparison, kind: str, tables) -> BaselineMoments | None:
    """Latest usable persisted control/treatment moments for the first-pair series.

    The "first pair" is the control against the first declared treatment (m14
    DEC-1) — the same pair the sizing header names. It is deliberately not
    ``contrast_pairs()[0]``: under ``all_pairs`` with a control declared late
    in the list that entry is a treatment-vs-treatment pair, which carries no
    baseline moments.
    """
    name_1, name_2 = experiment.control, experiment.treatments[0]
    rows = tables.load_results(
        experiment.name, comparison.metric, method_config_id=comparison.method.method_config_id
    )
    latest = None
    for row in rows:  # ascending by end_ts ⇒ the last match is the most data-rich look
        if str(row.get("name_1")) != name_1 or str(row.get("name_2")) != name_2:
            continue
        if row.get("insufficient_data"):
            continue
        if row.get("value_1") is None:
            continue
        latest = row
    if latest is None:
        return None

    value_1 = _num(latest.get("value_1"))
    size_1 = latest.get("size_1")
    size_2 = latest.get("size_2")
    ts = latest.get("end_ts")
    source = f"persisted @ {ts.isoformat() if ts is not None else '?'}"
    if value_1 is None or not size_1 or not size_2:
        return None

    if kind == FRACTION:
        std_1 = _num(latest.get("std_1"))
        value_2 = _num(latest.get("value_2"))
        std_2 = _num(latest.get("std_2"))
        if std_1 is None or std_2 is None or value_2 is None:
            return None
        if not (0.0 < value_1 < 1.0 and 0.0 < value_2 < 1.0 and std_1 > 0 and std_2 > 0):
            return None
        nobs_1 = value_1 * (1.0 - value_1) / (std_1**2)
        nobs_2 = value_2 * (1.0 - value_2) / (std_2**2)
        return BaselineMoments(FRACTION, value_1, nobs_1, nobs_2, None, source)

    std_1 = _num(latest.get("std_1"))
    if std_1 is None or std_1 <= 0:
        return None
    # M9 WP1 persists the control arm's value↔covariate correlation beside its std, and
    # the rows are already filtered to THIS comparison's method_config_id — so a non-NULL
    # corr_coef_1 is this method's own CUPED correlation, never another method's.
    # `_num` maps NULL/NaN/inf to None; `usable_corr` makes the final call.
    corr_1 = _num(latest.get("corr_coef_1"))
    return BaselineMoments(SAMPLE, value_1, float(size_1), float(size_2), std_1, source, corr_1)


def _num(value) -> float | None:
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None

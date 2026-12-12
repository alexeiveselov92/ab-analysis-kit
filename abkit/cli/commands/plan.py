"""Implementation of ``abk plan`` — the printer over the planning API
(m5-implementation-plan.md WP6; cli-and-dx.md §1; m17 APP-2).

The planner itself is :func:`abkit.planning.plan.plan_experiment`; this module
validates the options, opens (and closes) the manager, prints the tree — or,
under ``--json``, one JSON document — and turns a :class:`PlanningError` into
the click error it always was. The text is pinned byte for byte by
``tests/cli/test_plan_golden.py``.

Strictly read-only (D11): no lock, no ``_ab_*`` writes. Honest refusals (D10):
ratio metrics and resampling (bootstrap) methods have no versioned power formula
→ SKIPPED with a reason, never sized with invented math. A genuine harness
failure (bad selection / ``--baseline`` / warehouse error) exits non-zero; a
by-design refusal does not.

The engine's private names (``_plan_comparison``, ``_build_runtime``,
``_resolve_arrival_rate``, ``_plan_ratio``) stay importable from here: the
first maps a ``PlanningError`` to the click exception its callers expect, the
rest are the library's own functions.
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, time
from typing import Any

import click

from abkit.cli._output import echo_done, echo_error, echo_tree
from abkit.cli.commands._context import load_project_context
from abkit.config import select_experiments
from abkit.config.experiment_config import TrafficForecast
from abkit.core.period_planner import as_local_datetime
from abkit.planning.plan import (
    ExperimentPlan,
    PlanningError,
    PlanOptions,
    _binding_required_n,
    _plan_ratio,
    build_runtime,
    contrast_powered,
    plan_comparison,
    plan_experiment,
    plan_warnings,
    preflight,
    resolve_arrival_rate,
    resolved_correction,
    validate_options,
    validate_plan_inputs,
)
from abkit.planning.sizing import (
    FRACTION,
    ComparisonPlan,
    ContrastSizing,
    is_powered,
)
from abkit.stats.correction import READ_TIME_CORRECTIONS


def _first_error(exc: ValueError) -> str:
    """A model refusal in one sentence, not pydantic's dump of the input."""
    errors = getattr(exc, "errors", None)
    if callable(errors):
        found = errors()
        if found:
            return str(found[0].get("msg", exc)).removeprefix("Value error, ")
    return str(exc)


#: The library's own functions under the names this module's callers import.
_build_runtime = build_runtime
_resolve_arrival_rate = resolve_arrival_rate
_resolved_correction = resolved_correction
__all__ = ["_build_runtime", "_plan_ratio", "_resolve_arrival_rate", "run_plan"]


def _click_error(exc: PlanningError) -> click.ClickException:
    """The click exception ``abk plan`` raised for this refusal before APP-2."""
    if exc.param_hint is not None:
        return click.BadParameter(str(exc), param_hint=exc.param_hint)
    return click.ClickException(str(exc))


def _plan_comparison(*args: Any, **kwargs: Any) -> ComparisonPlan:
    """:func:`plan_comparison`, with its refusal as the click error it was."""
    try:
        return plan_comparison(*args, **kwargs)
    except PlanningError as exc:
        raise _click_error(exc) from exc


def run_plan(
    select: tuple[str, ...],
    metric: str | None,
    mde: float | None,
    power: float | None,
    alpha: float | None,
    baseline: tuple[str, ...],
    from_history: str | None,
    arrival_rate: float | None,
    profile: str | None,
    *,
    as_json: bool = False,
    audience: str | None = None,
    traffic_share: float | None = None,
    history_until: date | None = None,
    forecast_total: float | None = None,
    forecast_days: int | None = None,
    forecast_note: str | None = None,
) -> None:
    context = load_project_context(require_profiles=True)
    if not as_json:
        click.echo(f"Project root: {context.root}")

    try:
        overrides = validate_plan_inputs(
            alpha=alpha,
            power=power,
            mde=mde,
            arrival_rate=arrival_rate,
            baseline_specs=baseline,
            from_history=from_history,
        )
    except PlanningError as exc:
        raise _click_error(exc) from exc
    forecast = None
    if forecast_total is not None or forecast_days is not None or forecast_note is not None:
        if forecast_total is None:
            raise click.BadParameter(
                "--forecast-days/--forecast-note describe --forecast-total: pass it too "
                "(a steady flow is --arrival-rate)",
                param_hint="--forecast-total",
            )
        try:
            forecast = TrafficForecast(total=forecast_total, days=forecast_days, note=forecast_note)
        except ValueError as exc:
            raise click.BadParameter(_first_error(exc), param_hint="--forecast-total") from exc
    options = PlanOptions(
        metric=metric,
        mde=mde,
        power=power,
        alpha=alpha,
        baselines=overrides,
        from_history=from_history,
        arrival_rate=arrival_rate,
        audience=audience,
        traffic_share=traffic_share,
        forecast=forecast,
        history_until=history_until,
    )
    try:
        validate_options(options)
    except PlanningError as exc:
        raise _click_error(exc) from exc

    selected, selection_warnings = select_experiments(context.root, select)
    if not as_json:
        for warning in selection_warnings:
            click.echo(click.style(f"  ⚠ {warning}", fg="yellow"))
        if not selected:
            echo_done("Nothing selected.")
            return

    plans: list[ExperimentPlan] = []
    failures: list[dict[str, str]] = []
    for _, experiment in selected:
        try:
            plan = _plan_with_own_manager(experiment, context, profile, options)
        except PlanningError as exc:
            if as_json:
                # Still ONE document: the plans already made, and the refusal
                # that stopped the run where text mode would print its error.
                _emit_json(context.root, plans, failures, selection_warnings, refused=exc)
                raise SystemExit(2) from exc
            raise _click_error(exc) from exc
        except Exception as exc:  # a warehouse/read failure on one experiment
            if not as_json:
                echo_error(experiment.name, f"plan failed: {exc}")
            failures.append({"experiment": experiment.name, "error": str(exc)})
            continue
        plans.append(plan)
        if not as_json:
            _print_plan(plan, context.project)

    if as_json:
        _emit_json(context.root, plans, failures, selection_warnings)
    else:
        failed = len(failures)
        echo_done(
            f"{len(selected)} experiment(s) planned" + (f", {failed} FAILED" if failed else "")
        )
    if failures:
        raise SystemExit(1)


def _emit_json(
    root: Any,
    plans: list[ExperimentPlan],
    failures: list[dict[str, str]],
    warnings: list[str],
    *,
    refused: PlanningError | None = None,
) -> None:
    document: dict[str, Any] = {
        "project_root": str(root),
        "plans": [plan.to_dict() for plan in plans],
        "failed": failures,
        "warnings": list(warnings),
        "refused": None,
    }
    if refused is not None:
        document["refused"] = {"message": str(refused), "option": refused.param_hint}
    click.echo(json.dumps(document, ensure_ascii=False))


def _plan_with_own_manager(
    experiment: Any, context: Any, profile: str | None, options: PlanOptions
) -> ExperimentPlan:
    """One experiment's plan over a manager opened for it and always closed.

    Opened inside the caller's per-experiment ``try``, as it always was: a
    connection failure is that experiment's ``plan failed``, not the command's.
    The request's own refusals (an unknown ``--metric``, a grid over
    ``max_looks``) run FIRST, without a connection — as they did before APP-2 —
    so a down warehouse cannot turn a typo into "plan failed".
    """
    preflight(experiment, project=context.project, options=options)
    manager = context.profiles.create_manager(profile)
    try:
        return plan_experiment(
            experiment,
            project=context.project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=manager,
            options=options,
            audiences_by_name=context.load_audiences()[0],
        )
    finally:
        manager.close()


def _print_plan(plan: ExperimentPlan, project: Any) -> None:
    _emit_plan(
        plan.experiment,
        project,
        plan.alphas,
        plan.power,
        plan.looks,
        None,
        plan.rows_per_refresh,
        list(plan.comparisons),
        warnings=list(plan.warnings),
    )


# ── rendering ──────────────────────────────────────────────────────────────────


def _fmt_effect(value: float | None, test_type: str) -> str:
    if value is None:
        return "—"
    if not math.isfinite(value):
        return "∞"
    if test_type == "relative":
        return f"{value * 100:.2f}%"
    return f"{value:.4g}"


def _fmt_n(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, float) and not math.isfinite(value):
        return "∞ (underpowered)"
    return f"{int(round(value)):,}"


def _correction_note(experiment, alphas, correction: str) -> str:
    """The header's alpha statement — the ONLY one `abk plan` prints.

    The per-comparison rows below it report sizing, never their own level, so a
    tier missing from this string is a tier the operator cannot see. m13 D8 added
    a third: an untiered guardrail is sized at the RAW alpha, and without naming
    it here the header actively contradicts the guardrail row beneath it. m13
    STAT-1b added the family the levels were divided by, for the same reason: at
    three arms `vs_control` and `all_pairs` print DIFFERENT main alphas off the
    same arm count, and only this string says why.

    It is APPENDED rather than folded into the main/secondary branch because it
    can equal ``main`` numerically (3 arms with one screening metric) while still
    being a different tier — a value-equality test would drop it exactly when the
    coincidence makes it most confusing.

    ``correction`` is REQUIRED rather than defaulted (m13 STAT-1): under a
    read-time scheme every level printed here is the raw alpha, and a caller that
    forgot to pass the scheme would print the most misleading header of the three
    — a per-comparison level that no comparison is actually judged at.
    """
    note = (
        f"main {alphas.main:.4g} / secondary {alphas.secondary:.4g}"
        if alphas.secondary is not None and alphas.secondary != alphas.main
        else f"per-comparison {alphas.main:.4g}"
    )
    if alphas.contrasts == "vs_control" and alphas.groups_count > 2 and alphas.main != alphas.alpha:
        # The divisor is g−1, not C(g,2) — say which family bought the level, or
        # the number cannot be reconciled with the arm count beside it. Gated on
        # the level having actually MOVED, the way the guardrail clause below is
        # gated on its tier existing: under `correction: none` nothing was
        # divided by anything, and naming a family there would explain a
        # division that did not happen.
        note += " (vs_control family)"

    if alphas.guardrail is not None and any(c.is_guardrail for c in experiment.comparisons):
        note += f" / guardrail {alphas.guardrail:.4g} (uncorrected)"

    if correction in READ_TIME_CORRECTIONS:
        # A read-time scheme has no compute-time level to print: every row carries
        # the RAW alpha and the decision is recomputed over the family at read time.
        # Silence would leave the header claiming the sizing level IS the decision
        # level, which is the optimistic direction — Holm's own first step is α/m.
        note += (
            f" — {correction} is applied read-time, so the level above is the raw "
            "alpha this plan sizes at; the decision threshold depends on the "
            "family's p-values"
        )
    return note


def _emit_plan(
    experiment, project, alphas, power, looks, grid, rows_per_refresh, plans, *, warnings=None
) -> None:
    """Print one experiment's plan tree.

    ``grid`` is unused and kept positional: callers (and tests) have always
    passed it, and the look count they also pass is what the tree prints.
    ``warnings`` is the plan's own (``ExperimentPlan.warnings``); a caller with
    loose parts gets them recomputed by the same function.
    """
    correction_note = _correction_note(
        experiment, alphas, _resolved_correction(experiment, project)
    )
    header = f"{experiment.name}: plan · α raw={alphas.alpha:.4g} → {correction_note} · power {power:.2f}"

    children: list[str] = []
    for plan in plans:
        children.extend(_plan_lines(plan))

    cadence = _fmt_cadence(experiment)
    children.append(
        f"looks: {looks} planned · cadence {cadence} · horizon "
        f"{_fmt_instant(experiment.horizon_ts)} · ~{rows_per_refresh:,} "
        f"_ab_results rows/full-refresh"
    )
    if experiment.is_sub_day():
        children.append("  sub-day: each look ≤ one day of fact rows (day-grained state, §6.4)")

    if warnings is None:
        warnings = plan_warnings(experiment, project, looks)
    echo_tree(header, children, warnings=warnings or None)


def _plan_lines(plan: ComparisonPlan) -> list[str]:
    tag = f"[{plan.role} · {plan.method_name}" + (
        f" · {plan.test_type}]" if plan.test_type else "]"
    )
    if plan.refused is not None:
        return [f"{plan.metric} {tag} — SKIPPED: {plan.refused}"]

    assert plan.baseline is not None and plan.result is not None
    b = plan.baseline
    if plan.kind == FRACTION:
        base = f"baseline prop={b.baseline:.4g} · n={_fmt_n(b.n)}/{_fmt_n(b.n_other)} trials"
    else:
        base = (
            f"baseline mean={b.baseline:.4g} std={b.std:.4g} · n={_fmt_n(b.n)}/{_fmt_n(b.n_other)}"
        )
    lines = [f"{plan.metric} {tag} — {base} ({b.source})"]

    r = plan.result
    parts: list[str] = []
    if plan.target_mde is not None:
        powered = is_powered(plan)
        flag = " ✓ powered" if powered else " ✗ underpowered" if powered is False else ""
        parts.append(
            f"target MDE {_fmt_effect(plan.target_mde, plan.test_type or 'relative')} → "
            f"required {_fmt_n(r.required_n)}/arm{flag}"
        )
        if r.achieved_power is not None:
            parts.append(f"power@MDE {r.achieved_power:.2f}")
    else:
        parts.append("no target MDE (pass --mde or set comparison.min_effect for required-N)")
    parts.append(f"achievable MDE {_fmt_effect(r.achievable_mde, plan.test_type or 'relative')}")
    lines.append("  " + " · ".join(parts))
    lines.extend(_contrast_lines(plan))
    if plan.runtime is not None:
        lines.extend(_runtime_lines(plan.runtime))
        lines.extend(_supply_lines(plan))
    for note in plan.notes:
        lines.append(f"  ⚠ {note}")
    return lines


def _contrast_lines(plan: ComparisonPlan) -> list[str]:
    """The other declared vs-control contrasts (m14 DEC-5(b)).

    Through `0.8.0` this was a WARNING — "sizing is shown for one contrast only"
    — which named the omission without saying whether it mattered. It usually
    does not: the required N depends on the pair only through the ALLOCATION
    RATIO, so contrasts sharing a ratio share their sizing and one sentence is
    the honest report.

    Two numbers are deliberately NOT printed per contrast, because they would be
    the headline pair's wearing another pair's name (review finding): the
    achievable MDE and the achieved power are solved from
    ``moments.observed_ratio`` — a RETROSPECTIVE bound read off data that exists
    only for the pair the moments came from — and never see ``plan_ratio``.
    ``required_n`` is the one forward-looking solve.

    The collapse test is on the RATIOS, not on the resulting numbers: with no
    target MDE every ``required_n`` is ``None``, so a numeric comparison called
    a 60/30/10 split "identical" — a claim about the config that nothing had
    examined.
    """
    if not plan.contrasts or plan.result is None:
        return []
    total = len(plan.contrasts) + 1
    if all(c.plan_ratio == plan.plan_ratio for c in plan.contrasts):
        return [
            f"  all {total} declared vs-control contrasts share this allocation "
            "ratio, so they size the same"
        ]
    if plan.target_mde is None:
        ratios = ", ".join(f"{c.pair[1]} {c.plan_ratio:.3g}" for c in plan.contrasts)
        return [
            f"  {total} declared vs-control contrasts at DIFFERENT allocation ratios "
            f"({ratios}) — pass --mde for their required-N"
        ]

    lines = []
    for contrast in plan.contrasts:
        powered = _contrast_powered(plan, contrast)
        flag = " ✓ powered" if powered else " ✗ underpowered" if powered is False else ""
        lines.append(
            f"  {contrast.pair[0]} vs {contrast.pair[1]} (ratio {contrast.plan_ratio:.3g}) — "
            f"required {_fmt_n(contrast.result.required_n)}/arm{flag}"
        )
    binding = max(
        plan.contrasts,
        key=lambda c: c.result.required_n if c.result.required_n is not None else -1,
    )
    head_n = plan.result.required_n
    if (
        head_n is not None
        and binding.result.required_n is not None
        and binding.result.required_n > head_n
    ):
        # The runtime line below is the HEADLINE contrast's, and a plan reading
        # "✓ powered · 23d" while a declared contrast needs twice the control
        # units past its own horizon is the failure the replaced warning at
        # least gestured at.
        lines.append(
            f"  the binding contrast is {binding.pair[0]} vs {binding.pair[1]} "
            f"({_fmt_n(binding.result.required_n)}/arm) — the timing below is the "
            "headline contrast's"
        )
    return lines


def _contrast_powered(plan: ComparisonPlan, contrast: ContrastSizing) -> bool | None:
    """``is_powered`` for one contrast — the library's, so text and JSON agree."""
    return contrast_powered(plan, contrast)


def _fmt_days(days: float | None) -> str:
    if days is None:
        return "—"
    if not math.isfinite(days):
        return "∞"
    if days < 1.0:
        return f"{days * 24:.1f}h"
    return f"{days:,.1f}d"


def _fmt_rate(rate: float) -> str:
    # a low-traffic derived rate can be < 1/day; ",.0f" would round it to a
    # self-contradictory "0 units/day" beside a finite runtime, so keep 2 dp under 1.
    return f"{rate:,.2f}" if rate < 1.0 else f"{rate:,.0f}"


def _runtime_lines(rt) -> list[str]:
    """The WP-A timing lines: days-to-N and (for a sequential design) the ASN."""
    if rt.rate_control_per_day is None:
        return [f"  runtime: n/a — {rt.rate_source}"]
    matures = (
        f" (incl. {rt.maturity_days}d to mature)"
        if rt.maturity_days
        and rt.days_to_required_n is not None
        and math.isfinite(rt.days_to_required_n)
        else ""
    )
    lines = [
        f"  runtime ≈ {_fmt_days(rt.days_to_required_n)} to required-N{matures} "
        f"@ {_fmt_rate(rt.rate_control_per_day)} units/day/arm ({rt.rate_source}) · "
        f"horizon {_fmt_days(rt.horizon_days)}"
    ]
    if rt.asn is not None:
        a = rt.asn
        # ASN is the expected STOPPING N (horizon-capped), not a smaller sample
        # requirement than the fixed required-N. When it lands below required-N (the
        # underpowered/horizon-capped regime) say so, so the juxtaposition can't read as
        # "sequential concludes in fewer samples than a fixed test" (cli-and-dx §1).
        tail = (
            " · horizon-capped expected-stop, not a lower requirement"
            if rt.asn_below_required
            else ""
        )
        lines.append(
            f"  sequential ASN ≈ {_fmt_n(a.asn_n_h1)}/arm (≈ {_fmt_days(a.asn_days_h1)}) "
            f"at target effect · P(win by horizon) {a.prob_win_by_horizon * 100:.0f}% · "
            f"null ASN ≈ {_fmt_n(a.asn_n_h0)}/arm{tail}"
        )
    elif rt.asn_note is not None:
        lines.append(f"  sequential ASN: n/a — {rt.asn_note}")
    return lines


def _supply_lines(plan: ComparisonPlan) -> list[str]:
    """A batch forecast's answer: are the people it brings enough?"""
    arrival = plan.runtime.arrival if plan.runtime is not None else None
    if arrival is None or arrival.supply is None:
        return []
    people = arrival.people_for(_binding_required_n(plan))
    if people is None:
        return []
    short = people - arrival.supply
    verdict = "enough" if short <= 0 else f"NOT enough — about {math.ceil(short):,} more needed"
    return [
        f"  people: {math.ceil(people):,} must come, the forecast brings "
        f"{arrival.supply:,.0f} — {verdict}"
    ]


def _fmt_instant(value: date | datetime) -> str:
    """A window edge for the terminal: date alone at midnight, else date + time.

    Fed the LOCAL config value, not ``grid.horizon_ts`` — the grid edge is
    naive UTC, so a Moscow experiment configured ``horizon_ts: 2024-07-15``
    would otherwise print an unlabelled ``2024-07-14 21:00:00``, which is
    neither what was written nor a local time. Echoing the config keeps the
    line readable and, at UTC, byte-identical to the pre-m10 output.
    """
    local = as_local_datetime(value)
    return local.date().isoformat() if local.time() == time.min else local.isoformat(sep=" ")


def _fmt_cadence(experiment) -> str:
    segments = experiment.cadence_segments()
    if len(segments) == 1 and segments[0][1] is None:
        return _fmt_seconds(segments[0][0])
    return " → ".join(
        _fmt_seconds(every) + (f"/until {_fmt_seconds(until)}" if until else "")
        for every, until in segments
    )


def _fmt_seconds(seconds: int) -> str:
    for unit, size in (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60)):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"

"""The agent-facing reads (m17 APP-3, §3 "Read set"): what an MCP tool answers.

``queries.py`` keeps the dashboard's shapes (ms-epoch timestamps, the row the
page renders). This module answers an AGENT. Every timestamp is ISO-8601,
every number is plain JSON (``serialize.to_jsonable``), and every reply says
what its numbers mean.

Each function wraps one existing library seam and computes nothing itself
(m17 §0.2 point 2):
- the overview row is ``build_experiment_row_safe``;
- the readout is ``readout.evaluate()`` through ``load_experiment_readout``;
- the series is the persisted rows;
- calibration is ``find_calibration``;
- plans are ``abkit.planning``.

Every database read runs inside one pooled connection
(``handle.require_pool().checkout(wait=handle.pool_wait)``). A planning call takes the handle's
``plan_limits``. Over a limit it is refused, never clamped (D12).
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from abkit.control.errors import InvalidRequestError, NotFoundError, NotReadyError
from abkit.control.serialize import ms_to_iso, to_jsonable

if TYPE_CHECKING:
    from abkit.config.experiment_config import ExperimentConfig
    from abkit.control.project import ProjectHandle

#: The most persisted looks one ``query_series`` reply carries. A series is a
#: page, not a dataset (m17 §0.2 point 3); the reply says when it was cut.
MAX_SERIES_POINTS = 500

#: The overview row's ms-epoch fields, re-stamped as ISO for an agent.
_ROW_MS_FIELDS = ("start_ts", "horizon_ts", "last_end_ts")


def web_link(handle: ProjectHandle, route: str) -> str | None:
    """The web page for *route* (``e/<experiment>``, ``metrics/<metric>``), or
    None where the door has no web. A person can open it; an agent should hand
    it over rather than describe where to click."""
    base = getattr(handle, "web_url", None)  # a stand-in handle may not carry it
    if base is None:
        return None
    from urllib.parse import quote

    head, _, rest = route.partition("/")
    return f"{base}#/{head}/{quote(rest, safe='/')}" if rest else f"{base}#/{head}"


def _url(handle: ProjectHandle, route: str) -> dict[str, str]:
    """``{"url": …}`` to spread into a reply, or nothing where there is no web."""
    link = web_link(handle, route)
    return {} if link is None else {"url": link}


def _with_url(reply: dict[str, Any], url: str | None) -> dict[str, Any]:
    if url is not None:
        reply["url"] = url
    return reply


def _experiment(handle: ProjectHandle, name: str) -> ExperimentConfig:
    entry = handle.experiment_entry(name)
    if entry is not None:
        return entry[1]
    names = sorted(c.name for _p, c in handle.served_experiments())
    folded = {n.casefold(): n for n in names}
    if name.casefold() in folded:  # a person types the name the way they say it
        entry = handle.experiment_entry(folded[name.casefold()])
        if entry is not None:
            return entry[1]
    if name in (getattr(handle, "metrics", {}) or {}):
        raise NotFoundError(
            f"{name!r} is a metric, not an experiment: query_metric_history(name={name!r}) "
            "lists every experiment that measures it"
        )
    import difflib

    close = difflib.get_close_matches(name.casefold(), list(folded), n=3, cutoff=0.6)
    hint = f" Did you mean {', '.join(repr(folded[c]) for c in close)}?" if close else ""
    shown = ", ".join(names[:20]) + (
        f" … ({len(names)} in all; list_experiments)" if len(names) > 20 else ""
    )
    raise NotFoundError(f"unknown experiment {name!r}.{hint} Served: {shown or 'none'}")


#: The web's groups, by the words a person sees: the list's tabs and the chip on
#: the experiment page. A person quotes these to an agent ("it says Needs a
#: fix"), so the agent must be able to read them, not guess where they live.
WEB_GROUPS = {
    "fix": "Needs a fix",
    "decide": "To decide",
    "running": "Running",
    "soon": "Upcoming",
    "done": "Finished",
}


def web_state(experiment: ExperimentConfig, row: dict[str, Any], now_ms: int) -> dict[str, Any]:
    """What the web shows for this experiment: its group, the headline word and why.

    A mirror of ``web/src/platform/format.ts`` ``judge`` — the same order of
    checks, the same words. It reads only the row's fields, so it decides
    nothing the readout did not. Keep the two in step: a person reads one and
    asks an agent who reads the other.
    """
    status = row.get("status") or experiment.status or "running"
    done = status in ("concluded", "archived")
    start = row.get("start_ts")
    notes: list[str] = []
    horizon = row.get("horizon_ts")
    if not done and horizon is not None and horizon <= now_ms and status == "running":
        notes.append(
            "the planned end has passed but the experiment is still marked running; "
            "set `status: concluded` once it is decided"
        )

    def state(group: str, word: str, why: str) -> dict[str, Any]:
        group = "done" if done and group != "soon" else group
        return {
            "group": group,
            "label": WEB_GROUPS[group],
            "word": word,
            "why": why,
            "notes": notes,
        }

    if not done and (status == "design" or (start is not None and start > now_ms)):
        return state(
            "soon",
            "In design" if status == "design" else "Starts later",
            "Not collecting data yet.",
        )
    if row.get("error"):
        return state("fix", "Couldn't compute", "The last update failed; `error` says why.")
    verdict = row.get("verdict")
    if verdict is None:
        return state("running", "No data yet", "Nothing has been computed for it yet.")
    arm = row.get("leader") or next(
        (
            v["pair"]["t"]
            for v in row.get("verdicts") or ()
            if v.get("role", "vs_control") == "vs_control"
        ),
        None,
    )
    metric = row.get("main_metric") or "the main metric"
    if row.get("srm_flag"):
        return state(
            "fix",
            "On hold: split is off",
            "The groups got a different share of the traffic than planned (SRM check failed), "
            "so the numbers cannot be trusted until the assignment is fixed.",
        )
    if row.get("guardrail_regressed"):
        regressed = row.get("regressed_guardrails") or []
        what = ", ".join(f"{r['metric']} (in {r['arm']})" for r in regressed) or "a safety metric"
        return state(
            "fix",
            "Safety metric got worse",
            f"{what} got significantly worse — look at it before shipping"
            + (f", even though {arm} won on {metric}" if verdict == "WIN" and arm else "")
            + ".",
        )
    main = next((c for c in experiment.comparisons if c.metric == row.get("main_metric")), None)
    if main is not None and not main.direction_declared and verdict in ("WIN", "LOSE"):
        up = (row.get("effect") or 0) >= 0
        return state(
            "decide",
            f"{arm} is {'higher' if up else 'lower'}" if arm else ("Higher" if up else "Lower"),
            f"Which way is good is not set for {metric} (desired_direction), so it is not called better or worse.",
        )
    if verdict == "WIN":
        return state(
            "decide", f"Ship {arm}" if arm else "Better", f"{metric} improved against control."
        )
    if verdict == "LOSE":
        return state("decide", "Worse — roll back", f"{metric} got worse against control.")
    if verdict == "FLAT":
        return state("decide", "No difference", f"No change worth acting on in {metric}.")
    if row.get("insufficient"):
        return state("running", "Not enough data", "Too little data so far to compare the groups.")
    if not row.get("is_horizon"):
        return state("running", "Too early", "No clear result yet; the planned end is ahead.")
    return state(
        "decide", "No clear winner", f"The planned end has passed and {metric} did not separate."
    )


def list_experiments(handle: ProjectHandle) -> dict[str, Any]:
    """One row per served experiment: status, headline verdict, effect + CI, SRM.

    The headline is the dashboard row's — ``readout.evaluate()``'s over the FULL
    cumulative series (m11). The sparkline is dropped: an agent reads numbers,
    and the series is ``query_series``.
    """
    from abkit.control.queries import experiment_row

    rows = []
    now_ms = int(time.time() * 1000)
    for _path, experiment in handle.served_experiments():
        row = redact_row_error(handle, dict(experiment_row(handle, experiment.name, "all")))
        row["web"] = web_state(experiment, row, now_ms)
        row.pop("spark", None)
        row.pop("dir", None)
        for key in _ROW_MS_FIELDS:
            row[key] = ms_to_iso(row.get(key))
        rows.append(_with_url(row, web_link(handle, f"e/{experiment.name}")))
    reply = {"project": handle.name, "count": len(rows), "experiments": rows}
    return to_jsonable(_with_url(reply, getattr(handle, "web_url", None)))


def redact_report_payload(handle: ProjectHandle, payload: dict[str, Any]) -> dict[str, Any]:
    """A report payload with each metric's SQL withheld unless ``--expose-sql``.

    ``build_report_payload`` carries ``metrics[].query`` — the metric's raw SQL,
    which no renderer shows but every baked page holds in its source. The SQL
    reads (``get_metric``, ``get_unit_query``) follow ``expose_sql``, so the
    hosted report page must too (m17 APP-9 review). The localhost dashboard
    and ``abk run --report`` keep it: their reader is the operator.
    """
    if not handle.expose_sql:
        for metric in payload.get("metrics") or ():
            metric["query"] = None
    return payload


def redact_row_error(handle: ProjectHandle, row: dict[str, Any]) -> dict[str, Any]:
    """A dashboard row with its ``error`` cut to the exception TYPE on a door
    that does not expose errors.

    The row builder records ``"<Type>: <message>"``, and a warehouse message can
    quote the metric SQL, a host or a user. Every door that hands a row out
    calls this — the MCP read here and the web's ``/row`` (m17 APP-8) — so one
    door cannot be weaker than the other about the same data.
    """
    if row.get("error") and not handle.errors_exposed:
        row["error"] = f"{str(row['error']).split(':', 1)[0]} (details withheld by this server)"
    return row


def get_experiment(handle: ProjectHandle, name: str) -> dict[str, Any]:
    """The experiment's declaration: arms, control, contrasts, window, comparisons."""
    experiment = _experiment(handle, name)
    from abkit.pipeline import comparison_alpha, effective_alphas

    alphas = effective_alphas(experiment, handle.project)
    return to_jsonable(
        {
            "name": experiment.name,
            **_url(handle, f"e/{experiment.name}"),
            "status": experiment.status,
            "description": experiment.description,
            "owner": experiment.owner,
            "external_id": experiment.external_id,
            "tags": experiment.tags or [],
            "unit_key": experiment.unit_key,
            "variants": list(experiment.assignment.variants),
            "control": experiment.control,
            "treatments": list(experiment.treatments),
            "expected_split": dict(experiment.assignment.expected_split),
            "contrasts": experiment.contrasts,
            "declared_pairs": [list(pair) for pair in experiment.contrast_pairs()],
            "timezone": experiment.timezone,
            "start": experiment.start_instant(),
            "horizon": experiment.horizon_instant(),
            "cadence": [
                {"every_seconds": every, "until_seconds": until}
                for every, until in experiment.cadence_segments()
            ],
            "sequential": bool(experiment.sequential.enabled),
            "alpha": alphas.alpha,
            "correction": (
                experiment.correction
                if experiment.correction is not None
                else handle.project.statistics.correction
            ),
            "comparisons": [
                {
                    "metric": comparison.metric,
                    "role": (
                        "main"
                        if comparison.is_main_metric
                        else "guardrail" if comparison.is_guardrail else "secondary"
                    ),
                    "method": comparison.method.name,
                    "params": dict(comparison.method.params),
                    "method_config_id": comparison.method.method_config_id,
                    "effective_alpha": comparison_alpha(comparison, alphas),
                    "min_effect": comparison.min_effect,
                    "desired_direction": comparison.desired_direction,
                    "direction_declared": comparison.direction_declared,
                }
                for comparison in experiment.comparisons
            ],
            "note": "start/horizon are UTC instants; the window is [start, horizon)",
        }
    )


def get_readout(handle: ProjectHandle, name: str) -> dict[str, Any]:
    """The decision layer: every declared pair's verdict, the rollups, SRM.

    ``readout`` is ``null`` when nothing was computed for this experiment yet —
    a verdict over zero rows would be a claim about data that does not exist
    (the m11 DASH-7 rule).
    """
    experiment = _experiment(handle, name)
    from abkit.notify.dispatch import load_experiment_readout
    from abkit.tuning.overview import verdict_cells

    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        loaded = load_experiment_readout(experiment, slot.tables, project=handle.project)
        # what the web shows, on the same connection (no second pool slot)
        cells = None if loaded is None else verdict_cells(experiment, handle.project, slot.tables)
    if loaded is None:
        return {
            "experiment": experiment.name,
            **_url(handle, f"e/{experiment.name}"),
            "readout": None,
            "reason": "no computed results for this experiment yet — run `abk run`",
        }
    readout, rows = loaded
    row = redact_row_error(handle, cells or {})
    return to_jsonable(
        {
            "experiment": experiment.name,
            **_url(handle, f"e/{experiment.name}"),
            "web": web_state(experiment, row, int(time.time() * 1000)),
            "readout": readout.to_dict(),
            "rows_read": len(rows),
            "note": (
                "verdicts are over the FULL cumulative series; a treatment_pair verdict "
                "is evidence between two treatments, never a ship decision"
            ),
        }
    )


def _stored_pair_mde(row: dict) -> float | None:
    """The look's pair MDE from its stored columns, ``None`` unless both arms have
    one — the report's rule (``reporting.builder._stored_pair_mde``): a half-present
    pair means one arm is undetectable, and the finite arm alone would fake power."""
    values = []
    for key in ("mde_1", "mde_2"):
        value = row.get(key)
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        values.append(abs(number))
    return max(values)


def _row_warnings(row: dict) -> list[str]:
    """The method's own notes on one look (a JSON array in ``_ab_results.warnings``)."""
    cell = row.get("warnings")
    if not cell:
        return []
    try:
        parsed = json.loads(cell) if isinstance(cell, str) else cell
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    seen: list[str] = []
    for item in parsed:
        text = str(item)
        if text not in seen:
            seen.append(text)
    return seen


def query_series(
    handle: ProjectHandle,
    name: str,
    metric: str,
    *,
    pair: Sequence[str] | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """One comparison's cumulative looks for one declared pair, newest last.

    ``pair`` defaults to the control against the first treatment. Each look is
    cumulative from the start, NOT a daily point: the last one is the series'
    current estimate. At most ``limit`` (≤ :data:`MAX_SERIES_POINTS`) of the
    MOST RECENT looks are returned; ``truncated`` says when older ones were left
    out.
    """
    experiment = _experiment(handle, name)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_SERIES_POINTS:
        raise InvalidRequestError(f"limit must be in 1..{MAX_SERIES_POINTS}, got {limit}")
    comparison = next((c for c in experiment.comparisons if c.metric == metric), None)
    if comparison is None:
        have = ", ".join(c.metric for c in experiment.comparisons)
        raise NotFoundError(f"{metric!r} is not a comparison of {name!r} (have: {have})")
    wanted = (
        (experiment.control, experiment.treatments[0])
        if pair is None
        else (str(pair[0]), str(pair[1])) if len(pair) == 2 else None
    )
    if wanted is None or wanted not in set(experiment.contrast_pairs()):
        declared = [list(p) for p in experiment.contrast_pairs()]
        raise InvalidRequestError(f"pair must be one of the declared pairs {declared}")
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        if not slot.tables.results_table_exists():
            rows: list[dict] = []
        else:
            rows = slot.tables.load_results(
                experiment.name, metric, method_config_id=comparison.method.method_config_id
            )
    series = [
        row
        for row in rows
        if (str(row["name_1"]), str(row["name_2"])) == wanted and row.get("end_ts") is not None
    ]
    series.sort(key=lambda row: row["end_ts"])
    kept = series[-limit:]
    fields = (
        "end_ts",
        "effect",
        "left_bound",
        "right_bound",
        "pvalue",
        "alpha",
        "reject",
        "ci_kind",
        "value_1",
        "value_2",
        "size_1",
        "size_2",
        "insufficient_data",
        "srm_flag",
    )
    return to_jsonable(
        {
            "experiment": experiment.name,
            **_url(handle, f"e/{experiment.name}"),
            "metric": metric,
            "pair": list(wanted),
            "method": comparison.method.name,
            "points": [
                {
                    **{field: row.get(field) for field in fields},
                    "mde": _stored_pair_mde(row),
                    "cov_value_1": row.get("cov_value_1"),
                    "cov_value_2": row.get("cov_value_2"),
                }
                for row in kept
            ],
            "total_looks": len(series),
            "truncated": len(series) > len(kept),
            "note": "each look is cumulative from the start; end_ts is the look's exclusive edge",
        }
    )


def get_results_overview(handle: ProjectHandle, name: str) -> dict[str, Any]:
    """Every comparison of one experiment at a glance: each declared CONTROL pair's
    latest look, its decision and how that decision was corrected.

    One reply for the whole results view, so a page can show twenty metrics without
    twenty series reads. Per comparison and treatment: the latest cumulative look
    (values, sizes, effect, interval, the stored PER-ROW alpha), ``significant`` —
    the COMPOSED decision at that look (``readout.composed_significance_by_row``,
    the family rule the readout uses; ``null`` when the look is not informative) —
    the readout's verdict for a main comparison and ``regressed`` for a safety one.
    Nothing is computed here that the readout does not compute itself; the day-by-day
    history of one comparison is ``query_series``.

    ``correction`` says how each comparison's level was set: ``scheme`` (resolved
    experiment → project), ``raw_alpha``, the comparison's planned ``alpha`` and
    ``corrected`` — a compute-time scheme corrected it when its alpha is below the
    raw one; a read-time scheme corrects every member of a family of more than one.
    """
    experiment = _experiment(handle, name)
    from abkit.notify.dispatch import load_experiment_readout
    from abkit.pipeline.analyze import (
        comparison_alpha,
        effective_alphas,
        effective_guardrail_correction,
        effective_secondary_correction,
        is_other,
    )
    from abkit.pipeline.readout import READ_TIME_CORRECTIONS, composed_significance_by_row
    from abkit.tuning.overview import comparison_test_type

    project = handle.project
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        loaded = load_experiment_readout(experiment, slot.tables, project=project)
    readout, rows = loaded if loaded is not None else (None, [])
    significance = composed_significance_by_row(experiment, rows, project=project) if rows else {}

    raw_alpha = experiment.alpha if experiment.alpha is not None else project.statistics.alpha
    scheme = experiment.correction or project.statistics.correction
    alphas = effective_alphas(experiment, project)
    read_time = scheme in READ_TIME_CORRECTIONS
    guardrails_out = effective_guardrail_correction(experiment, project) == "none"
    others_out = effective_secondary_correction(experiment, project) == "none"
    control = experiment.control
    family = sum(
        len(experiment.treatments)
        for c in experiment.comparisons
        if not (read_time and guardrails_out and c.is_guardrail)
        and not (read_time and others_out and is_other(c))
    )

    verdicts = {
        (v.metric, v.name_2): v
        for v in (readout.verdicts if readout is not None else ())
        if v.role == "vs_control"
    }
    regressed: dict[tuple[str, str], bool] = {}
    for verdict in verdicts.values():
        for status in verdict.guardrails:
            if status.name_1 == control:
                key = (status.metric, status.name_2)
                regressed[key] = regressed.get(key, False) or bool(status.regressed)

    comparisons = []
    for comparison in experiment.comparisons:
        series_id = comparison.method.method_config_id
        by_pair: dict[str, list[dict]] = {}
        for row in rows:
            if (
                row.get("metric") == comparison.metric
                and row.get("method_config_id") == series_id
                and str(row["name_1"]) == control
                and row.get("end_ts") is not None
            ):
                by_pair.setdefault(str(row["name_2"]), []).append(row)
        planned_alpha = comparison_alpha(comparison, alphas)
        # The declaration took this comparison out of the correction on purpose
        # (`guardrail_correction`/`secondary_correction: none`), whatever the scheme.
        opted_out = (guardrails_out and comparison.is_guardrail) or (
            others_out and is_other(comparison)
        )
        in_family = not (read_time and opted_out)
        corrected = (
            in_family and family > 1 if read_time else planned_alpha < raw_alpha * (1 - 1e-12)
        )
        pairs = []
        for treatment in experiment.treatments:
            series = sorted(by_pair.get(treatment, []), key=lambda r: r["end_ts"])
            if not series:
                pairs.append({"treatment": treatment, "looks": 0})
                continue
            last = series[-1]
            verdict = verdicts.get((comparison.metric, treatment))
            pairs.append(
                {
                    "treatment": treatment,
                    "looks": len(series),
                    "end_ts": last["end_ts"],
                    "effect": last.get("effect"),
                    "left_bound": last.get("left_bound"),
                    "right_bound": last.get("right_bound"),
                    "pvalue": last.get("pvalue"),
                    "alpha": last.get("alpha"),
                    "reject": last.get("reject"),
                    "significant": significance.get(
                        (comparison.metric, control, treatment, last["end_ts"])
                    ),
                    "ci_kind": last.get("ci_kind"),
                    "value_1": last.get("value_1"),
                    "value_2": last.get("value_2"),
                    "size_1": last.get("size_1"),
                    "size_2": last.get("size_2"),
                    "insufficient_data": last.get("insufficient_data"),
                    "srm_flag": last.get("srm_flag"),
                    "verdict": None if verdict is None else verdict.verdict,
                    "rationale": [] if verdict is None else list(verdict.rationale),
                    "caveats": [] if verdict is None else list(verdict.caveats),
                    "mde": None if verdict is None else verdict.mde,
                    "warnings": _row_warnings(last),
                    "regressed": (
                        regressed.get((comparison.metric, treatment))
                        if comparison.is_guardrail
                        else None
                    ),
                }
            )
        metric = handle.metrics.get(comparison.metric)
        comparisons.append(
            {
                "metric": comparison.metric,
                "description": getattr(metric, "description", None),
                "metric_type": None if metric is None else metric.type,
                "role": (
                    "main"
                    if comparison.is_main_metric
                    else "guardrail" if comparison.is_guardrail else "secondary"
                ),
                "desired_direction": comparison.desired_direction,
                # False: the config never said which way is good (the default
                # `increase` decided the verdict) — the web words it neutrally
                "direction_declared": comparison.direction_declared,
                "test_type": comparison_test_type(comparison),
                "method": comparison.method.name,
                "method_params": dict(comparison.method.params),
                "min_effect": comparison.min_effect,
                "correction": {
                    "scheme": scheme,
                    "raw_alpha": raw_alpha,
                    "alpha": planned_alpha,
                    "read_time": read_time,
                    "corrected": corrected,
                    # the experiment declared this tier uncorrected (only when a
                    # scheme other than `none` would otherwise have corrected it)
                    "opted_out": bool(opted_out and scheme != "none"),
                    # read-time: how many comparisons the family rule weighs together
                    "family": (family if in_family else 1) if read_time else None,
                    # compute-time: what the raw alpha was divided by for this tier
                    "divided_by": (
                        round(raw_alpha / planned_alpha)
                        if corrected and not read_time and planned_alpha
                        else None
                    ),
                },
                "pairs": pairs,
            }
        )
    return to_jsonable(
        {
            "experiment": experiment.name,
            **_url(handle, f"e/{experiment.name}"),
            "control": control,
            "treatments": list(experiment.treatments),
            "computed": loaded is not None,
            "srm_flag": None if readout is None else readout.srm_flag,
            "srm_pvalue": None if readout is None else readout.srm_pvalue,
            "warnings": [] if readout is None else list(readout.warnings),
            "comparisons": comparisons,
            "note": (
                "each pair is the latest cumulative look against the control; `significant` "
                "is the family decision at that look, `reject` the row's own interval; a "
                "verdict is given for main comparisons only"
            ),
        }
    )


def get_calibration(handle: ProjectHandle, name: str) -> dict[str, Any]:
    """The A/A calibration state of every comparison — the explore chip's lookup.

    Beside the chip state (``find_calibration``, keyed by metric,
    ``method_config_id`` and the EFFECTIVE alpha), each comparison carries the
    persisted cell that lookup matched (``cell``: power, achieved MDE, coverage,
    the always-valid column — whatever that ``abk validate`` measured) and the
    OTHER methods the latest invocation scored on its metric (``alternatives``,
    the Recommended one flagged). ``family`` is the latest invocation's composed
    sweep. Every number is a persisted ``_ab_aa_runs`` value; nothing is
    recomputed.
    """
    experiment = _experiment(handle, name)
    import math

    from abkit.pipeline import comparison_alpha, effective_alphas
    from abkit.reporting.calibration import build_calibration_block, matrix_row
    from abkit.tuning.recompute import find_calibration, resolve_fpr_budget

    alphas = effective_alphas(experiment, handle.project)
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        aa_rows = (
            slot.tables.get_aa_runs(experiment.name) if slot.tables.aa_runs_table_exists() else []
        )
    block = build_calibration_block(aa_rows) or {}
    latest = block.get("matrix_rows") or []
    comparisons = []
    for comparison in experiment.comparisons:
        alpha = comparison_alpha(comparison, alphas)
        mcid = comparison.method.method_config_id
        status = find_calibration(
            aa_rows,
            comparison.metric,
            mcid,
            alpha,
            budget=resolve_fpr_budget(handle.project, alpha, handle.metrics.get(comparison.metric)),
        )
        # the row the lookup read: newest successful cell for this key AT this alpha
        matched = [
            row
            for row in aa_rows
            if row.get("metric") == comparison.metric
            and row.get("method_config_id") == mcid
            and row.get("status") == "success"
            and row.get("fpr") is not None
            and row.get("alpha") is not None
            and math.isclose(float(row["alpha"]), alpha, rel_tol=1e-9, abs_tol=1e-12)
        ]
        newest = max(
            matched,
            key=lambda row: (row.get("created_at") is not None, row.get("created_at")),
            default=None,
        )
        comparisons.append(
            {
                "metric": comparison.metric,
                **vars(status),
                "method": comparison.method.name,
                "method_config_id": mcid,
                "checked_at": None if newest is None else newest.get("created_at"),
                "cell": None if newest is None else matrix_row(newest),
                "alternatives": [
                    row
                    for row in latest
                    if row["metric"] == comparison.metric and row["method_config_id"] != mcid
                ],
            }
        )
    caveats = []
    if len(experiment.assignment.variants) > 2 and aa_rows:
        caveats.append(
            "the calibration lookup does not know WHICH contrast a row calibrated: a "
            "multi-arm row written before abkit 0.9.0 pooled every arm, so its power and "
            "achieved MDE describe a design nobody runs — re-run `abk validate` after "
            "upgrading"
        )
    return to_jsonable(
        {
            "experiment": experiment.name,
            **_url(handle, f"e/{experiment.name}/checks"),
            "comparisons": comparisons,
            "family": block.get("family"),
            "runs_read": len(aa_rows),
            "caveats": caveats,
            "note": (
                "fpr is the share of A/A placebos (no true effect) that came out "
                "significant at one look; a comparison is trustworthy when it stays "
                "within budget. power and coverage exist only when the check planted "
                "an effect (`abk validate --inject-effect`)"
            ),
        }
    )


def get_traffic_check(handle: ProjectHandle, name: str) -> dict[str, Any]:
    """After launch: the enrolled cohort against the experiment's saved ``forecast:``.

    The cohort is ``_ab_cohort_looks`` — every arm's units at each look, written
    by every run that loads the cohort — and the forecast is taken after its ``share``.
    ``check`` is ``null`` when nothing was forecast (the plan read history).
    """
    experiment = _experiment(handle, name)
    forecast = experiment.forecast
    if forecast is None:
        return {
            "experiment": experiment.name,
            **_url(handle, f"e/{experiment.name}/checks"),
            "check": None,
            "reason": "no traffic forecast was saved with this experiment",
        }
    from abkit.planning.forecast_check import check_forecast

    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        rows = (
            slot.tables.load_cohort_looks(experiment.name)
            if slot.tables.cohort_looks_table_exists()
            else []
        )
    came: dict[Any, int] = {}
    for row in rows:
        came[row["end_ts"]] = came.get(row["end_ts"], 0) + int(row["units"] or 0)
    check = check_forecast(forecast, experiment.grid().start_ts, sorted(came.items()))
    return to_jsonable(
        {
            "experiment": experiment.name,
            **_url(handle, f"e/{experiment.name}/checks"),
            "check": check.to_dict(),
            "note": (
                "came = every arm's units at each look (the people who saw the change); "
                "expected = the forecast times its share, accrued evenly over its days"
            ),
        }
    )


def list_metrics(handle: ProjectHandle) -> dict[str, Any]:
    """Every metric in the project's library: type, columns, description, tags.

    ``plan_methods`` lists, per metric type, the methods a draft can declare and
    how the planner sizes each (:func:`abkit.planning.method_choices`).
    """
    from abkit.planning import method_choices

    metrics = [_metric_summary(handle, metric) for metric in handle.metrics.values()]
    metrics.sort(key=lambda m: m["name"])
    stats = handle.project.statistics
    return to_jsonable(
        {
            "count": len(metrics),
            "metrics": metrics,
            "plan_methods": method_choices(handle.project),
            # what a draft inherits when the plan page sets nothing
            "plan_defaults": {
                "alpha": stats.alpha,
                "correction": stats.correction,
                "secondary_correction": stats.secondary_correction,
            },
        }
    )


def get_metric(handle: ProjectHandle, name: str) -> dict[str, Any]:
    """One metric. Its SQL is included only when the door exposes SQL."""
    metric = handle.metrics.get(name)
    if metric is None:
        raise NotFoundError(f"unknown metric {name!r}")
    summary = _metric_summary(handle, metric)
    if handle.expose_sql:
        try:
            summary["sql"] = metric.get_query_text(handle.project_root)
        except Exception as exc:  # noqa: BLE001 — a missing file is the metric's, not the call's
            summary["sql"] = None
            summary["sql_error"] = type(exc).__name__
    return to_jsonable(summary)


def query_metric_history(handle: ProjectHandle, name: str) -> dict[str, Any]:
    """One metric across every served experiment that measures it.

    Per experiment and per declared CONTROL pair: the latest look's effect and
    interval (the series' current estimate — looks are cumulative), and, for a
    main comparison, ``readout.evaluate()``'s verdict over the full series —
    the same readout ``get_readout`` returns, never one re-derived here. An
    experiment that measures the metric but has no rows yet is listed with
    ``pairs: []``, so the page can say "not computed" instead of hiding it.

    ``test_type`` says how to read ``effect``: ``relative`` is a fraction of
    the control, ``absolute`` is in the metric's own unit. Effects of
    different experiments are comparable only on the same scale.
    """
    if name not in handle.metrics:
        raise NotFoundError(f"unknown metric {name!r}")
    from abkit.notify.dispatch import load_experiment_readout
    from abkit.tuning.overview import comparison_test_type

    measuring = [
        (experiment, comparison)
        for _path, experiment in handle.served_experiments()
        for comparison in experiment.comparisons
        if comparison.metric == name
    ]
    entries: list[dict[str, Any]] = []
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        for experiment, comparison in measuring:
            loaded = load_experiment_readout(experiment, slot.tables, project=handle.project)
            verdicts: dict[tuple[str, str], Any] = {}
            rows: list[dict] = []
            if loaded is not None:
                readout, rows = loaded
                verdicts = {
                    (v.name_1, v.name_2): v
                    for v in readout.verdicts
                    if v.metric == name and v.role == "vs_control"
                }
            control = experiment.control
            series_id = comparison.method.method_config_id
            latest: dict[tuple[str, str], dict] = {}
            for row in rows:
                pair = (str(row["name_1"]), str(row["name_2"]))
                if (
                    row.get("metric") != name
                    or row.get("method_config_id") != series_id
                    or pair[0] != control
                    or row.get("end_ts") is None
                ):
                    continue
                if pair not in latest or row["end_ts"] > latest[pair]["end_ts"]:
                    latest[pair] = row
            pairs = []
            for treatment in experiment.treatments:
                row = latest.get((control, treatment))
                if row is None:
                    continue
                verdict = verdicts.get((control, treatment))
                pairs.append(
                    {
                        "treatment": treatment,
                        "end_ts": row["end_ts"],
                        "effect": row.get("effect"),
                        "left_bound": row.get("left_bound"),
                        "right_bound": row.get("right_bound"),
                        "pvalue": row.get("pvalue"),
                        "reject": row.get("reject"),
                        "insufficient_data": row.get("insufficient_data"),
                        "srm_flag": row.get("srm_flag"),
                        "verdict": None if verdict is None else verdict.verdict,
                    }
                )
            entries.append(
                {
                    "experiment": experiment.name,
                    **_url(handle, f"e/{experiment.name}"),
                    "description": experiment.description,
                    "owner": experiment.owner,
                    "tags": list(experiment.tags or []),
                    "status": experiment.status,
                    "start": experiment.start_instant(),
                    "horizon": experiment.horizon_instant(),
                    "control": control,
                    "role": (
                        "main"
                        if comparison.is_main_metric
                        else "guardrail" if comparison.is_guardrail else "secondary"
                    ),
                    "desired_direction": comparison.desired_direction,
                    "direction_declared": comparison.direction_declared,
                    "test_type": comparison_test_type(comparison),
                    "pairs": pairs,
                }
            )
    return to_jsonable(
        {
            "metric": _metric_summary(handle, handle.metrics[name]),
            "count": len(entries),
            "experiments": entries,
            "note": (
                "each pair is the latest cumulative look against the control; a verdict is "
                "given for main comparisons only; compare effects only on the same test_type"
            ),
        }
    )


# ── audiences ───────────────────────────────────────────────────────────────


def list_audiences(handle: ProjectHandle) -> dict[str, Any]:
    """The audience library: who a change can reach, and which experiments use each."""
    used: dict[str, list[str]] = {}
    for _path, experiment in handle.served_experiments():
        name = getattr(experiment, "audience", None)
        if name:
            used.setdefault(name, []).append(experiment.name)
    audiences = [
        _audience_summary(audience, used.get(audience.name, []))
        for audience in handle.audiences.values()
    ]
    audiences.sort(key=lambda a: a["name"])
    problems = list(handle.audience_problems)
    if not handle.errors_exposed:
        problems = [problem.split(":", 1)[0] for problem in problems]
    return to_jsonable(
        {
            "count": len(audiences),
            "audiences": audiences,
            "problems": problems,
            "note": (
                "An audience is who a change reaches (unit_id + entry_ts per row). "
                "Plan on one with plan_draft's `audience`; read its daily inflow with "
                "query_audience_inflow."
            ),
        }
    )


def get_audience(handle: ProjectHandle, name: str) -> dict[str, Any]:
    """One audience. Its SQL is included only when the door exposes SQL."""
    audience = handle.audiences.get(name)
    if audience is None:
        raise NotFoundError(f"unknown audience {name!r}")
    used = [
        experiment.name
        for _path, experiment in handle.served_experiments()
        if getattr(experiment, "audience", None) == name
    ]
    summary = _audience_summary(audience, used)
    if handle.expose_sql:
        try:
            summary["sql"] = audience.get_query_text(handle.project_root)
        except Exception as exc:  # noqa: BLE001 — a missing file is the audience's
            summary["sql"] = None
            summary["sql_error"] = type(exc).__name__
    return to_jsonable(summary)


def query_audience_inflow(
    handle: ProjectHandle, name: str, *, days: int = 28, timezone: str = "UTC"
) -> dict[str, Any]:
    """Who entered the audience, day by day, over the *days* before today."""
    from datetime import datetime
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from abkit.planning.audience import audience_inflow

    audience = handle.audiences.get(name)
    if audience is None:
        raise NotFoundError(f"unknown audience {name!r}")
    if not 1 <= days <= 366:
        raise InvalidRequestError("days must be between 1 and 366 (argument: days)")
    limit = (handle.plan_limits.max_history_days if handle.plan_limits else None) or None
    if limit is not None and days > limit:
        raise InvalidRequestError(
            f"{days} days is longer than this server's {limit}-day history limit "
            "(argument: days)"
        )
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidRequestError(f"unknown timezone {timezone!r} (argument: timezone)") from exc
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        try:
            reply = audience_inflow(
                audience,
                handle.project_root,
                _manager(slot),
                end_day=datetime.now(zone).date(),
                days=days,
                timezone=timezone,
            )
        except Exception as exc:  # noqa: BLE001 — the author's SQL failed in the warehouse
            detail = str(exc) if handle.errors_exposed else type(exc).__name__
            raise InvalidRequestError(f"audience {name!r} failed: {detail}") from exc
    return to_jsonable(reply)


def _audience_summary(audience: Any, used_by: list[str]) -> dict[str, Any]:
    return {
        "name": audience.name,
        "description": audience.description,
        "owner": audience.owner,
        "tags": list(audience.tags or []),
        "used_by": sorted(used_by),
    }


def _metric_summary(handle: ProjectHandle, metric: Any) -> dict[str, Any]:
    columns = {
        role: getattr(metric.columns, role, None)
        for role in ("variant", "value", "covariate", "count", "nobs", "numerator", "denominator")
        if getattr(metric.columns, role, None) is not None
    }
    return {
        "name": metric.name,
        **_url(handle, f"metrics/{metric.name}"),
        "type": metric.type,
        "description": getattr(metric, "description", None),
        "tags": list(getattr(metric, "tags", None) or []),
        "unit_key": getattr(metric, "unit_key", None),
        "columns": columns,
        "planned_with": handle.project.statistics.method_for(str(metric.type)),
    }


# ── planning ────────────────────────────────────────────────────────────────


def plan_experiment(handle: ProjectHandle, name: str, **options: Any) -> dict[str, Any]:
    """``abk plan`` for one served experiment, as data (m17 APP-2)."""
    from abkit.planning import PlanOptions
    from abkit.planning import plan_experiment as plan

    experiment = _experiment(handle, name)
    options = _traffic_options(options)
    unknown = sorted(
        set(options.get("baselines") or {}) - {c.metric for c in experiment.comparisons}
    )
    if unknown:
        # The CLI ignores a --baseline for a metric the experiment does not
        # compare; an agent's typo would then silently fall back to the
        # persisted baseline, so this door refuses it.
        raise InvalidRequestError(
            f"baselines name metrics {name!r} does not compare: {', '.join(unknown)}"
        )
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot, _planning_refusals():
        result = plan(
            experiment,
            project=handle.project,
            project_root=handle.project_root,
            metrics_by_name=handle.metrics,
            manager=_manager(slot),
            options=PlanOptions(**options),
            limits=_limits(handle),
            audiences_by_name=handle.audiences,
        )
    return to_jsonable(result.to_dict())


def plan_draft(
    handle: ProjectHandle,
    draft: dict[str, Any],
    *,
    curve: Sequence[float] = (),
    approximate: bool = False,
    **options: Any,
) -> dict[str, Any]:
    """Plan an experiment that does not exist yet (m17 APP-2).

    ``curve`` (the web's plan page) adds each comparison's run time at those
    targets as ``curve`` — :func:`abkit.planning.plan.tradeoff_curve`, the same
    solve at other targets over the history this call already read.
    ``approximate`` sizes a resampling comparison as its type's closed-form
    method (the line carries ``sized_as`` and says so) instead of refusing it.
    """
    from abkit.planning import PlanOptions
    from abkit.planning import plan_draft as plan
    from abkit.planning.plan import tradeoff_curve

    parsed = _draft(draft)
    options = _traffic_options(options)
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot, _planning_refusals():
        result = plan(
            parsed,
            project=handle.project,
            project_root=handle.project_root,
            metrics_by_name=handle.metrics,
            manager=_manager(slot),
            options=PlanOptions(**options),
            limits=_limits(handle),
            audiences_by_name=handle.audiences,
            approximate=approximate,
        )
    out = result.to_dict()
    if curve:
        for line, comparison in zip(result.plan.comparisons, out["comparisons"], strict=True):
            comparison["curve"] = tradeoff_curve(line, curve)
    return to_jsonable(out)


def plan_metric_candidates(
    handle: ProjectHandle,
    draft: dict[str, Any],
    metrics: Sequence[str],
    *,
    power: float | None = None,
) -> dict[str, Any]:
    """Rank candidate primary metrics by the relative effect the draft could detect."""
    from abkit.planning import plan_metric_candidates as rank

    parsed = _draft(draft)
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot, _planning_refusals():
        result = rank(
            parsed,
            list(metrics),
            project=handle.project,
            project_root=handle.project_root,
            metrics_by_name=handle.metrics,
            manager=_manager(slot),
            power=power,
            limits=_limits(handle),
            audiences_by_name=handle.audiences,
        )
    return to_jsonable(result.to_dict())


def _limits(handle: ProjectHandle) -> Any:
    """The door's planning bounds, with error text governed by ``expose_sql``.

    One switch for every SQL-bearing text: a history render's failure can quote
    the metric query and a server path, so it is withheld exactly when the SQL
    itself would be.
    """
    from dataclasses import replace

    from abkit.planning import PlanLimits

    return replace(handle.plan_limits or PlanLimits(), expose_errors=handle.errors_exposed)


#: The library names a refused option by its CLI flag; an agent knows the
#: tool's argument.
_ARGUMENT_NAMES = {
    "--power": "power",
    "--alpha": "alpha",
    "--mde": "mde",
    "--arrival-rate": "arrival_rate",
    "--baseline": "baselines",
    "--from-history": "from_history",
    "--metric": "metric",
    "--audience": "audience",
    "--traffic-share": "traffic_share",
    "candidates": "metrics",
}


@contextmanager
def _planning_refusals() -> Iterator[None]:
    """A ``PlanningError`` is an expected refusal: re-raise it as the layer's own.

    The option it names rides in the message, so an agent learns WHICH argument
    to fix without a second error type to handle.
    """
    from abkit.planning import PlanningError

    try:
        yield
    except PlanningError as exc:
        argument = _ARGUMENT_NAMES.get(exc.param_hint or "", exc.param_hint)
        hint = f" (argument: {argument})" if argument else ""
        raise InvalidRequestError(f"{exc}{hint}") from exc


def _traffic_options(options: dict[str, Any]) -> dict[str, Any]:
    """A door's ``forecast`` (a mapping) and ``history_until`` (ISO text) as models."""
    from datetime import date

    from pydantic import ValidationError

    from abkit.config.experiment_config import TrafficForecast

    out = dict(options)
    forecast = out.get("forecast")
    if forecast is not None and not isinstance(forecast, TrafficForecast):
        try:
            out["forecast"] = TrafficForecast.model_validate(forecast)
        except ValidationError as exc:
            problems = "; ".join(str(error["msg"]) for error in exc.errors())
            raise InvalidRequestError(f"invalid forecast: {problems}") from exc
    until = out.get("history_until")
    if isinstance(until, str):
        try:
            out["history_until"] = date.fromisoformat(until)
        except ValueError as exc:
            raise InvalidRequestError(
                f"history_until must be a day (YYYY-MM-DD), got {until!r}"
            ) from exc
    return out


def _draft(draft: dict[str, Any]) -> Any:
    from pydantic import ValidationError

    from abkit.planning import DraftExperiment

    try:
        return DraftExperiment.model_validate(draft)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'draft'}: {error['msg']}"
            for error in exc.errors()
        )
        raise InvalidRequestError(f"invalid draft: {problems}") from exc


def _manager(slot: Any) -> Any:
    if slot.manager is None:
        raise NotReadyError("this project's connection has no raw manager to plan with")
    return slot.manager


# ── the local exploratory path's server half (m17 APP-7b) ───────────────────


def _comparison_settings(handle: ProjectHandle, name: str, metric: str) -> tuple[Any, ...]:
    from abkit.local import LocalError
    from abkit.local.settings import method_settings, select_comparison

    experiment = _experiment(handle, name)
    metric_config = handle.metrics.get(metric)
    if metric_config is None:
        raise NotFoundError(f"unknown metric {metric!r}")
    try:
        comparison = select_comparison(experiment, metric)
    except LocalError as exc:
        raise NotFoundError(str(exc)) from exc
    settings = method_settings(experiment, comparison, metric_config, handle.project)
    return experiment, comparison, metric_config, settings


def _signed(handle: ProjectHandle, settings: dict[str, Any]) -> str | None:
    from abkit.control.signing import sign_settings

    if not handle.settings_secret:
        return None
    return sign_settings(handle.name, settings, handle.settings_secret)


_SIGNATURE_NOTE = (
    "A valid signature proves these settings are the server's, unaltered — not that "
    "any number was computed with them. Check one with get_settings_check."
)


def get_method_settings(handle: ProjectHandle, name: str, metric: str) -> dict[str, Any]:
    """The resolved comparison (D8): what a local computation must use, signed.

    Unsigned (``signature: null``) on a door that holds no key — the stdio door.
    """
    _e, _c, _m, settings = _comparison_settings(handle, name, metric)
    signature = _signed(handle, settings)
    return to_jsonable(
        {
            "settings": settings,
            "signature": signature,
            "signed": signature is not None,
            "note": (
                _SIGNATURE_NOTE
                if signature is not None
                else "this server holds no signing key; the settings are unsigned"
            ),
        }
    )


def get_settings_check(
    handle: ProjectHandle, settings: dict[str, Any], signature: str | None
) -> dict[str, Any]:
    """Whether *settings* + *signature* are this server's, unaltered (D8).

    ``verified`` is ``None`` on a door with no key: it cannot answer, and saying
    "False" would accuse a dict nobody here could have checked.
    """
    from abkit.control.signing import verify_settings

    if not isinstance(settings, dict):
        raise InvalidRequestError("settings must be the dict get_method_settings returned")
    if handle.settings_secret is None:
        return {
            "verified": None,
            "current": None,
            "note": "this server holds no signing key, so it cannot verify a signature",
        }
    verified = bool(signature) and verify_settings(
        handle.name, settings, signature or "", handle.settings_secret
    )
    current = _settings_current(handle, settings) if verified else None
    if not verified:
        note = (
            "NOT this project's settings as the server issued them, or altered since — "
            "do not present numbers computed with them as the team's method"
        )
    elif current:
        note = "issued by this server for this project, unaltered, and still current"
    else:
        note = (
            "issued by this server for this project and unaltered, but the experiment's "
            "configuration has changed since — they are no longer the team's method"
        )
    return {"verified": verified, "current": current, "note": note}


def _settings_current(handle: ProjectHandle, settings: dict[str, Any]) -> bool:
    """Whether *settings* still equal what the config resolves to now.

    A signature proves issuance, not freshness: a dict signed before an alpha
    or method change keeps verifying, so the check also re-resolves it.
    """
    try:
        _e, _c, _m, now = _comparison_settings(
            handle, str(settings.get("experiment")), str(settings.get("metric"))
        )
    except NotFoundError:
        return False
    return bool(now == settings)


def get_unit_query(
    handle: ProjectHandle, name: str, metric: str, at: str | None = None
) -> dict[str, Any]:
    """The SQL that yields one cutoff's per-unit file, never the rows (D7).

    ``metric_sql`` is the cumulative window exactly as ``abk run`` renders it;
    ``preperiod_sql`` (CUPED from a pre-period only) is the covariate render,
    joined by ``join_rule``. The caller runs both through a warehouse tool of
    their own, saves the results, writes ``sidecar`` next to the metric file as
    ``<file>.abk.json`` and calls ``compare_file`` (``covariate_file=`` for the
    pre-period result). Built on the render-only cohort path: one ``LIMIT 1``
    probe at most, never a cohort snapshot (review #11). SQL-bearing, so it is
    refused unless this door exposes SQL (review #12).
    """
    from datetime import datetime, timedelta

    from abkit.compute.unit_export import resolve_cutoff
    from abkit.loaders.exposure_source import EmptyCohortError, build_cohort_backend
    from abkit.local import LocalError, Sidecar
    from abkit.local.settings import check_settings

    if not handle.expose_sql:
        raise InvalidRequestError(
            "this server does not expose SQL, and get_unit_query returns nothing else — "
            "ask its operator to start it with --expose-sql, or use `abk export`"
        )
    experiment, comparison, metric_config, settings = _comparison_settings(handle, name, metric)
    try:
        check_settings(settings)
    except LocalError as exc:
        raise InvalidRequestError(str(exc)) from exc
    at_ts = None
    if at is not None:
        try:
            at_ts = datetime.fromisoformat(at.strip().removesuffix("Z"))
        except ValueError as exc:
            raise InvalidRequestError(f"at: {at!r} is not an ISO UTC instant") from exc
        if at_ts.tzinfo is not None:
            if at_ts.utcoffset() != timedelta(0):
                raise InvalidRequestError(
                    "at: give the cutoff as a UTC instant ('Z', '+00:00' or no offset)"
                )
            at_ts = at_ts.replace(tzinfo=None)

    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        try:
            cutoff = resolve_cutoff(experiment, handle.project, slot.tables, comparison, at_ts)
        except LocalError as exc:
            raise InvalidRequestError(str(exc)) from exc
        grid = experiment.grid(limit=handle.project.limits.max_looks)
        try:
            backend, _ = build_cohort_backend(
                _manager(slot), experiment, handle.project_root, grid, render_only=True
            )
        except EmptyCohortError as exc:
            raise NotReadyError(str(exc)) from exc
        metric_sql, preperiod_sql = backend.render_cutoff(
            comparison,
            metric_config,
            metric_config.get_query_text(handle.project_root),
            grid,
            cutoff,
        )

    role_map = metric_config.columns.role_map()
    columns = {"unit": experiment.unit_key, "variant": role_map["variant"]}
    columns.update({role: col for role, col in role_map.items() if role != "variant"})
    covariate_from = None
    join_rule = None
    if preperiod_sql is not None:
        covariate_from = {
            "unit": experiment.unit_key,
            "variant": role_map["variant"],
            "value": role_map["value"],
        }
        join_rule = {
            "kind": "left join on the unit",
            "metric_unit": experiment.unit_key,
            "preperiod_value": role_map["value"],
            "absent_or_null": 0.0,
            "text": (
                "Each unit of the metric result takes its pre-period value as the "
                "covariate; a unit with no pre-period row, or a NULL value, takes 0.0. "
                "compare_file(covariate_file=<the pre-period result>) applies this."
            ),
        }
    signature = _signed(handle, settings)
    sidecar = Sidecar(
        experiment=experiment.name,
        metric=metric_config.name,
        end_ts=cutoff.end_ts,
        pairs=settings["pairs"],
        n_samples=comparison.method.params.get("n_samples"),
        min_units_per_arm=settings["min_units_per_arm"],
        covariate_joined=bool(settings["uses_covariate"]),
        stratum_column=role_map.get("stratum"),
        stratum_type=None,
        settings=settings,
        columns=columns,
        rows=None,
        rows_note="the server returns SQL, not rows — nothing is certified",
        covariate_from=covariate_from,
        signature=signature,
    )
    return to_jsonable(
        {
            "experiment": experiment.name,
            **_url(handle, f"e/{experiment.name}"),
            "metric": metric_config.name,
            "end_ts": cutoff.end_ts.isoformat() + "Z",
            "metric_sql": metric_sql,
            "preperiod_sql": preperiod_sql,
            "join_rule": join_rule,
            "unit_sort": (
                "none needed: compare_file sorts each arm by the unit key as text, the "
                "order the pipeline's resampling indexes"
            ),
            "columns": columns,
            "stratum_note": (
                "a CSV turns the stratum into text; pass stratum_type= to compare_file "
                "(or save as Parquet) when the stratum is a number, or a stratified "
                "resample is a different draw"
                if role_map.get("stratum")
                else None
            ),
            "sidecar": sidecar.to_dict(),
            "settings": settings,
            "signature": signature,
            "note": (
                "Exploratory input. Run the SQL with your own warehouse access; this "
                "server never returns rows. Numbers computed from it are not a decision."
            ),
        }
    )

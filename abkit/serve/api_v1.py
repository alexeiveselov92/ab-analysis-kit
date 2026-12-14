"""``/api/v1`` — the hosted platform's JSON API (m17 APP-4, APP-8).

The HTTP twin of the MCP door, for the web and for scripts. Every route calls
the SAME control-layer function the matching MCP tool calls, so the two doors
answer with the same data and the same refusals. The project is always named
in the path.

Reads (GET)::

    GET /api/v1/me                                             whoami
    GET /api/v1/projects                                       list_projects
    GET /api/v1/projects/{p}/board                             the web's boot payload
    GET /api/v1/projects/{p}/experiments                       list_experiments
    GET /api/v1/projects/{p}/experiments/{e}                   get_experiment
    GET /api/v1/projects/{p}/experiments/{e}/row?window=       the dashboard row
    GET /api/v1/projects/{p}/experiments/{e}/readout           get_readout
    GET /api/v1/projects/{p}/experiments/{e}/series?metric=…   query_series
    GET /api/v1/projects/{p}/experiments/{e}/results           get_results_overview
    GET /api/v1/projects/{p}/experiments/{e}/calibration       get_calibration
    GET /api/v1/projects/{p}/experiments/{e}/traffic           get_traffic_check
    GET /api/v1/projects/{p}/experiments/{e}/plan              plan_experiment
    GET /api/v1/projects/{p}/experiments/{e}/source            get_experiment_source *
    GET /api/v1/projects/{p}/metrics                           list_metrics
    GET /api/v1/projects/{p}/metrics/{m}                       get_metric
    GET /api/v1/projects/{p}/metrics/{m}/history               query_metric_history
    GET /api/v1/projects/{p}/audiences                         list_audiences
    GET /api/v1/projects/{p}/audiences/{a}                     get_audience
    GET /api/v1/projects/{p}/audiences/{a}/inflow?days=        query_audience_inflow
    GET /api/v1/projects/{p}/plan?metric=…&audience=&share=    plan_draft (the web form)
    GET /api/v1/projects/{p}/jobs?limit=                       list_jobs *
    GET /api/v1/projects/{p}/jobs/{id}                         get_job *
    GET /api/v1/projects/{p}/jobs/{id}/log?offset=             the drawer's log *
    GET /api/v1/projects/{p}/proposals?limit=&cursor=          list_proposals *
    GET /api/v1/projects/{p}/audit?limit=                      the audit view *

Writes (POST, JSON body; only under ``--enable-writes``)::

    POST …/experiments/{e}/run | validate             {metric?}
    POST …/experiments/{e}/unlock/preview             {abandon_jobs?}
    POST …/experiments/{e}/unlock                     {confirm_token}
    POST …/experiments/{e}/clean/preview              {abandon_jobs?}
    POST …/experiments/{e}/clean                      {confirm_token}
    POST …/experiments/{e}/change                     {yaml, base_digest}
    POST …/experiments/{e}/delete/preview             {}
    POST …/experiments/{e}/delete                     {confirm_token}
    POST /api/v1/projects/{p}/experiments             {yaml, folder?, assignment_query?,
                                                       assignment_query_file?}
    POST /api/v1/projects/{p}/jobs/{id}/stop          {}
    POST /api/v1/projects/{p}/refresh                 {}

``*`` needs the platform tables, i.e. ``--enable-writes``; without them it is a
503 naming the flag.

**A write must prove it was not forged by another site** (m17 D3). The bearer
is added by the sign-in proxy, so a browser holding a session would attach it
to a cross-site form post too. A POST therefore needs:

- the ``X-Abk-Request`` header, which no form can send and which makes any
  cross-origin ``fetch`` preflight — a preflight this server never approves;
- ``Content-Type: application/json``;
- ``Sec-Fetch-Site: same-origin`` when the browser sends that header, and an
  ``Origin`` naming this host when it sends that one.

A script sends the header and no browser metadata, and passes.

**Strict inputs** (detectkit's ``e1e41d7`` design). An unknown query parameter
or body key, a repeated parameter, or a malformed value is a 400 naming what
the route accepts, so a typo cannot silently fall back to a default. Errors are
``{"error": …}`` with the control layer's status; a timeout is a 504 (for a
write: "it MAY already have taken effect"); anything unexpected is a 500 naming
only its type (the details go to the server log).
"""

from __future__ import annotations

import dataclasses
import functools
import json
import math
import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from abkit.control import BusyError, ControlError, InvalidRequestError, NotReadyError, reads
from abkit.control.registry import ProjectRegistry

PREFIX = "/api/v1"

#: The header a write must carry (m17 D3). Its presence is what matters: a form
#: cannot send it, and a cross-origin ``fetch`` that does is preflighted.
CSRF_HEADER = b"x-abk-request"

#: A posted body's cap. A YAML proposal is the largest thing posted (its own
#: cap is 512 kB); JSON escaping can roughly double that.
MAX_POST_BODY = 1_500_000

#: (name, kind, default). Query kinds: "str", "int", "float", "pair".
_Param = tuple[str, str, Any]
#: (name, kind, required). Body kinds: "str", "strlist".
_Field = tuple[str, str, bool]


@dataclass
class _Call:
    """Everything a route body may use."""

    registry: ProjectRegistry
    handle: Any
    args: dict[str, str]
    params: dict[str, Any]
    who: str | None
    writes: Any
    cancelled: threading.Event | None = None
    body: dict[str, Any] = field(default_factory=dict)

    def ctx(self) -> Any:
        if self.writes is None:
            raise NotReadyError(
                "this needs the platform tables, which only `abk serve --enable-writes` keeps"
            )
        return self.writes


@dataclass(frozen=True)
class _Route:
    pattern: tuple[str, ...]
    params: tuple[_Param, ...]
    run: Callable[[_Call], Any]
    tool: str
    method: str = "GET"
    fields: tuple[_Field, ...] = ()
    #: Renders metric SQL over a history window: under the planning budget.
    warehouse_cost: bool = False


def _w(name: str) -> Callable[..., Any]:
    """The write-set function *name*, imported on call (the control layer is
    importable without it, and the module stays cheap to import)."""

    def call(*args: Any, **kwargs: Any) -> Any:
        from abkit.control import writes  # noqa: PLC0415

        return getattr(writes, name)(*args, **kwargs)

    return call


def _post(
    pattern: tuple[str, ...],
    tool: str,
    fields: tuple[_Field, ...],
    run: Callable[[_Call], Any],
) -> _Route:
    return _Route(pattern, (), run, tool, method="POST", fields=fields)


_P = ("projects", "{project}")
_E = (*_P, "experiments", "{experiment}")
_J = (*_P, "jobs", "{job}")
_ROUTES: tuple[_Route, ...] = (
    _Route(("me",), (), lambda c: _w("whoami")(c.writes, c.who), "whoami"),
    _Route(("projects",), (), lambda c: c.registry.list_projects(), "list_projects"),
    _Route((*_P, "board"), (), lambda c: _board(c.handle), "board"),
    _Route(
        (*_P, "experiments"),
        (),
        lambda c: reads.list_experiments(c.handle),
        "list_experiments",
    ),
    _Route(
        _E, (), lambda c: reads.get_experiment(c.handle, c.args["experiment"]), "get_experiment"
    ),
    _Route(
        (*_E, "row"),
        (("window", "str", None),),
        lambda c: _row(c.handle, c.args["experiment"], c.params["window"]),
        "experiment_row",
    ),
    _Route(
        (*_E, "readout"),
        (),
        lambda c: reads.get_readout(c.handle, c.args["experiment"]),
        "get_readout",
    ),
    _Route(
        (*_E, "series"),
        (("metric", "str", None), ("pair", "pair", None), ("limit", "int", 100)),
        lambda c: reads.query_series(
            c.handle,
            c.args["experiment"],
            _required(c.params, "metric"),
            pair=c.params["pair"],
            limit=c.params["limit"],
        ),
        "query_series",
    ),
    _Route(
        (*_E, "results"),
        (),
        lambda c: reads.get_results_overview(c.handle, c.args["experiment"]),
        "get_results_overview",
    ),
    _Route(
        (*_E, "calibration"),
        (),
        lambda c: reads.get_calibration(c.handle, c.args["experiment"]),
        "get_calibration",
    ),
    _Route(
        (*_E, "traffic"),
        (),
        lambda c: reads.get_traffic_check(c.handle, c.args["experiment"]),
        "get_traffic_check",
    ),
    _Route(
        (*_E, "plan"),
        (
            ("metric", "str", None),
            ("mde", "float", None),
            ("power", "float", None),
            ("alpha", "float", None),
            ("from_history", "str", None),
            ("arrival_rate", "float", None),
            ("audience", "str", None),
            ("traffic_share", "float", None),
            ("history_until", "str", None),
            ("forecast_per_day", "float", None),
            ("forecast_total", "float", None),
            ("forecast_days", "int", None),
            ("forecast_note", "str", None),
        ),
        lambda c: reads.plan_experiment(
            c.handle, c.args["experiment"], **_forecast_params(c.params)
        ),
        "plan_experiment",
        warehouse_cost=True,
    ),
    _Route(
        (*_E, "source"),
        (),
        lambda c: _w("get_experiment_source")(c.handle, c.ctx(), c.who, c.args["experiment"]),
        "get_experiment_source",
    ),
    _Route((*_P, "metrics"), (), lambda c: reads.list_metrics(c.handle), "list_metrics"),
    _Route(
        (*_P, "metrics", "{metric}"),
        (),
        lambda c: reads.get_metric(c.handle, c.args["metric"]),
        "get_metric",
    ),
    _Route(
        (*_P, "metrics", "{metric}", "history"),
        (),
        lambda c: reads.query_metric_history(c.handle, c.args["metric"]),
        "query_metric_history",
    ),
    _Route((*_P, "audiences"), (), lambda c: reads.list_audiences(c.handle), "list_audiences"),
    _Route(
        (*_P, "audiences", "{audience}"),
        (),
        lambda c: reads.get_audience(c.handle, c.args["audience"]),
        "get_audience",
    ),
    _Route(
        (*_P, "audiences", "{audience}", "inflow"),
        (("days", "int", 28), ("timezone", "str", "UTC")),
        lambda c: reads.query_audience_inflow(
            c.handle, c.args["audience"], days=c.params["days"], timezone=c.params["timezone"]
        ),
        "query_audience_inflow",
        warehouse_cost=True,
    ),
    _Route(
        (*_P, "plan"),
        (
            ("metric", "str", None),
            ("metrics", "str", None),
            ("name", "str", None),
            ("arms", "int", 2),
            ("control_share", "float", None),
            ("contrasts", "str", None),
            ("correction", "str", None),
            ("secondary_correction", "str", None),
            ("sequential", "int", 0),
            ("days", "int", 14),
            ("start", "str", None),
            ("mde", "float", None),
            ("power", "float", None),
            ("alpha", "float", None),
            ("traffic", "float", None),
            ("audience", "str", None),
            ("share", "float", None),
            ("total", "float", None),
            ("over", "int", None),
            ("note", "str", None),
            ("until", "str", None),
        ),
        lambda c: _plan_draft(c.handle, c.params),
        "plan_draft",
        warehouse_cost=True,
    ),
    _Route(
        (*_P, "jobs"),
        (("limit", "int", 20),),
        lambda c: _w("list_jobs")(c.handle, c.ctx(), c.who, c.params["limit"]),
        "list_jobs",
    ),
    _Route(_J, (), lambda c: _w("get_job")(c.handle, c.ctx(), c.who, c.args["job"]), "get_job"),
    _Route(
        (*_J, "log"),
        (("offset", "int", 0),),
        lambda c: _w("get_job_log")(c.handle, c.ctx(), c.who, c.args["job"], c.params["offset"]),
        "get_job_log",
    ),
    _Route(
        (*_P, "proposals"),
        (("limit", "int", 20), ("cursor", "str", None)),
        lambda c: _w("list_proposals")(
            c.handle, c.ctx(), c.who, c.params["limit"], c.params["cursor"]
        ),
        "list_proposals",
    ),
    _Route(
        (*_P, "audit"),
        (("limit", "int", 50),),
        lambda c: _w("list_audit")(c.handle, c.ctx(), c.who, c.params["limit"]),
        "list_audit",
    ),
    # ── writes ───────────────────────────────────────────────────────────────
    _post(
        (*_E, "run"),
        "run_experiment",
        (("metric", "str", False),),
        lambda c: _w("run_experiment")(
            c.handle,
            c.ctx(),
            c.who,
            c.args["experiment"],
            c.body.get("metric"),
            cancelled=c.cancelled,
        ),
    ),
    _post(
        (*_E, "validate"),
        "run_validate",
        (("metric", "str", False),),
        lambda c: _w("run_validate")(
            c.handle,
            c.ctx(),
            c.who,
            c.args["experiment"],
            c.body.get("metric"),
            cancelled=c.cancelled,
        ),
    ),
    _post(
        (*_E, "unlock", "preview"),
        "preview_unlock",
        (("abandon_jobs", "strlist", False),),
        lambda c: _w("preview_unlock")(
            c.handle, c.ctx(), c.who, c.args["experiment"], c.body.get("abandon_jobs")
        ),
    ),
    _post(
        (*_E, "unlock"),
        "unlock",
        (("confirm_token", "str", True),),
        lambda c: _w("unlock")(
            c.handle,
            c.ctx(),
            c.who,
            c.args["experiment"],
            c.body["confirm_token"],
            cancelled=c.cancelled,
        ),
    ),
    _post(
        (*_E, "clean", "preview"),
        "preview_clean",
        (("abandon_jobs", "strlist", False),),
        lambda c: _w("preview_clean")(
            c.handle,
            c.ctx(),
            c.who,
            c.args["experiment"],
            abandon_jobs=c.body.get("abandon_jobs"),
            cancelled=c.cancelled,
        ),
    ),
    _post(
        (*_E, "clean"),
        "clean",
        (("confirm_token", "str", True),),
        lambda c: _w("clean")(
            c.handle,
            c.ctx(),
            c.who,
            c.args["experiment"],
            c.body["confirm_token"],
            cancelled=c.cancelled,
        ),
    ),
    _post(
        (*_E, "change"),
        "propose_experiment_change",
        (("yaml", "str", True), ("base_digest", "str", True)),
        lambda c: _w("propose_experiment_change")(
            c.handle,
            c.ctx(),
            c.who,
            c.args["experiment"],
            c.body["yaml"],
            c.body["base_digest"],
            cancelled=c.cancelled,
        ),
    ),
    _post(
        (*_E, "delete", "preview"),
        "preview_delete_experiment",
        (),
        lambda c: _w("preview_delete_experiment")(c.handle, c.ctx(), c.who, c.args["experiment"]),
    ),
    _post(
        (*_E, "delete"),
        "propose_experiment_delete",
        (("confirm_token", "str", True),),
        lambda c: _w("propose_experiment_delete")(
            c.handle,
            c.ctx(),
            c.who,
            c.args["experiment"],
            c.body["confirm_token"],
            cancelled=c.cancelled,
        ),
    ),
    _post(
        (*_P, "experiments"),
        "propose_experiment_create",
        (
            ("yaml", "str", True),
            ("folder", "str", False),
            ("assignment_query", "str", False),
            ("assignment_query_file", "str", False),
        ),
        lambda c: _w("propose_experiment_create")(
            c.handle,
            c.ctx(),
            c.who,
            c.body["yaml"],
            c.body.get("folder") or "",
            c.body.get("assignment_query"),
            c.body.get("assignment_query_file"),
            cancelled=c.cancelled,
        ),
    ),
    _post(
        (*_J, "stop"),
        "stop_job",
        (),
        lambda c: _w("stop_job")(c.handle, c.ctx(), c.who, c.args["job"], cancelled=c.cancelled),
    ),
    _post(
        (*_P, "refresh"),
        "refresh_project",
        (),
        lambda c: _w("refresh_project")(c.handle, c.ctx(), c.who, cancelled=c.cancelled),
    ),
)


#: The web's plan form names arms, not variants; these are the draft's names.
_DRAFT_ARMS = ("control", "b", "c", "d", "e")

#: The targets the plan page's slider stops at (relative changes): the reply
#: carries the run time at each, so the slider moves without a request.
PLAN_CURVE = (
    0.005, 0.01, 0.015, 0.02, 0.025, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08,
    0.1, 0.12, 0.15, 0.2, 0.25, 0.3,
)  # fmt: skip


def _plan_draft(handle: Any, params: dict[str, Any]) -> Any:
    """``plan_draft`` from the web's plan form.

    The form asks what a person planning knows: the metrics (``metrics``, a JSON
    list of ``{metric, role, method?, mde?, direction?}`` — ``role`` is
    ``main``/``secondary``/``guardrail``, ``mde`` the relative change to catch,
    or for a safety metric the harm that matters), the groups (``arms``, the
    control's share, which pairs are compared), how sure (``alpha``, ``power``,
    ``correction``, ``secondary_correction``, ``sequential``), who and how many
    (``audience``, ``traffic``/``total``+``over``, ``share``), when (``start``,
    ``days``) and a name; ``metric`` + ``mde`` is the one-main-metric shorthand.
    The reply carries each comparison's ``curve`` — the run time at every
    ``PLAN_CURVE`` target — so the page moves each metric's target without a
    further request. A resampling method is sized as its type's closed-form
    method (``sized_as`` on its line); its own method stays in the YAML.
    """
    from datetime import date  # noqa: PLC0415

    arms = params["arms"]
    if not 2 <= arms <= len(_DRAFT_ARMS):
        raise InvalidRequestError(f"arms must be in 2..{len(_DRAFT_ARMS)}, got {arms}")
    comparisons = _plan_metrics(params)
    main = next(c["metric"] for c in comparisons if c.get("is_main_metric"))
    variants = list(_DRAFT_ARMS[:arms])
    start = params["start"] or date.today().isoformat()
    draft: dict[str, Any] = {
        "name": params["name"] or "draft",
        "variants": variants,
        # the draft counts what the main metric counts: a club metric plans clubs,
        # and a draft fixed at user_id was refused as a unit mismatch
        **_metric_unit(handle, main),
        "start_ts": start,
        "duration_days": params["days"],
        "comparisons": comparisons,
        "from_history": True,
    }
    share = params["control_share"]
    if share is not None:
        if not 0.05 <= share <= 0.95:
            raise InvalidRequestError(f"control_share must be in 0.05..0.95, got {share}")
        rest = (1.0 - share) / (arms - 1)
        draft["expected_split"] = {v: (share if i == 0 else rest) for i, v in enumerate(variants)}
    for key, allowed in (
        ("contrasts", ("all_pairs", "vs_control")),
        ("correction", ("none", "bonferroni", "benjamini_hochberg", "holm")),
        ("secondary_correction", ("inherit", "none")),
    ):
        if params[key] is not None:
            if params[key] not in allowed:
                raise InvalidRequestError(f"{key} must be one of {', '.join(allowed)}")
            draft[key] = params[key]
    if params["sequential"] not in (0, 1):
        raise InvalidRequestError("sequential must be 0 or 1")
    if params["sequential"]:
        draft["sequential"] = True
    if params["alpha"] is not None:
        draft["alpha"] = params["alpha"]
    note = params["note"] or None
    if params["total"] is not None:
        # a batch: the plan answers "enough people?" instead of a run time alone
        draft["forecast"] = {"total": params["total"], "days": params["over"], "note": note}
    elif params["traffic"] is not None and note is not None:
        draft["forecast"] = {"per_day": params["traffic"], "note": note}
    elif params["traffic"] is not None:
        draft["traffic_per_day"] = params["traffic"]
    if params["audience"] is not None:
        draft["audience"] = params["audience"]
    if params["share"] is not None:
        # the part of the traffic — measured or forecast — the change reaches
        draft["traffic_share"] = params["share"]
    if params["until"] is not None:
        draft["history_until"] = params["until"]
    return reads.plan_draft(
        handle,
        draft,
        curve=PLAN_CURVE,
        approximate=True,
        mde=params["mde"],
        power=params["power"],
    )


#: How many metrics one web plan may carry (each is a history read).
_PLAN_METRICS_MAX = 12
_PLAN_ROLES = {"main", "secondary", "guardrail"}


def _plan_metrics(params: dict[str, Any]) -> list[dict[str, Any]]:
    """The draft's comparisons from ``metrics`` (JSON) or the ``metric`` shorthand."""
    import json  # noqa: PLC0415

    raw = params["metrics"]
    if raw is None:
        return [{"metric": _required(params, "metric"), "is_main_metric": True}]
    if params["metric"] is not None or params["mde"] is not None:
        raise InvalidRequestError(
            "with metrics, each metric carries its own mde: drop metric and mde"
        )
    try:
        items = json.loads(raw)
    except ValueError:
        raise InvalidRequestError("metrics must be a JSON list") from None
    if not isinstance(items, list) or not 1 <= len(items) <= _PLAN_METRICS_MAX:
        raise InvalidRequestError(f"metrics must be a JSON list of 1..{_PLAN_METRICS_MAX} entries")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or set(item) - {
            "metric",
            "role",
            "method",
            "mde",
            "direction",
        }:
            raise InvalidRequestError(
                "each metrics entry is {metric, role, method?, mde?, direction?}"
            )
        metric, role = item.get("metric"), item.get("role", "secondary")
        if not isinstance(metric, str) or not metric or metric in seen:
            raise InvalidRequestError("each metrics entry names a different metric")
        if role not in _PLAN_ROLES:
            raise InvalidRequestError(f"role must be one of {', '.join(sorted(_PLAN_ROLES))}")
        seen.add(metric)
        entry: dict[str, Any] = {
            "metric": metric,
            "is_main_metric": role == "main",
            "is_guardrail": role == "guardrail",
        }
        method = item.get("method")
        if method is not None:
            if not isinstance(method, str) or not method:
                raise InvalidRequestError("method is a method's name")
            entry["method"] = {"name": method}
        mde = item.get("mde")
        if mde is not None:
            if isinstance(mde, bool) or not isinstance(mde, int | float) or not 0 < mde < 10:
                raise InvalidRequestError("mde is a relative change in (0, 10)")
            entry["min_effect"] = float(mde)
        direction = item.get("direction")
        if direction is not None:
            if direction not in ("increase", "decrease"):
                raise InvalidRequestError("direction is increase or decrease")
            entry["desired_direction"] = direction
        out.append(entry)
    if not any(e["is_main_metric"] for e in out):
        raise InvalidRequestError("one metric must be the main one (role: main)")
    return out


def _metric_unit(handle: Any, metric: str) -> dict[str, Any]:
    """``{"unit_key": …}`` when the metric declares its unit, else nothing (the draft default)."""
    unit = getattr(handle.metrics.get(metric), "unit_key", None)
    return {"unit_key": unit} if unit else {}


def _forecast_params(params: dict[str, Any]) -> dict[str, Any]:
    """The query string's flat ``forecast_*`` fields as the one ``forecast`` option."""
    out = {k: v for k, v in params.items() if not k.startswith("forecast_")}
    fields = {
        "per_day": params["forecast_per_day"],
        "total": params["forecast_total"],
        "days": params["forecast_days"],
        "note": params["forecast_note"],
    }
    given = {k: v for k, v in fields.items() if v is not None}
    out["forecast"] = given or None
    return out


def _board(handle: Any) -> Any:
    from abkit.control import queries  # noqa: PLC0415

    return queries.board(handle)


def _row(handle: Any, name: str, window: str | None) -> Any:
    from abkit.control import queries  # noqa: PLC0415
    from abkit.tuning.dashboard_server import DEFAULT_WINDOW_PRESET  # noqa: PLC0415

    return reads.redact_row_error(
        handle, queries.experiment_row(handle, name, window or DEFAULT_WINDOW_PRESET)
    )


def _required(params: dict[str, Any], name: str) -> Any:
    if params.get(name) is None:
        raise InvalidRequestError(f"query parameter '{name}' is required")
    return params[name]


def _match(method: str, segments: list[str]) -> tuple[_Route, dict[str, str]] | None:
    for route in _ROUTES:
        if route.method != method or len(route.pattern) != len(segments):
            continue
        captured: dict[str, str] = {}
        for want, got in zip(route.pattern, segments, strict=True):
            if want.startswith("{"):
                if not got:
                    break
                captured[want[1:-1]] = got
            elif want != got:
                break
        else:
            return route, captured
    return None


def _methods_for(segments: list[str]) -> list[str]:
    """The methods some route answers on this path (for a 405's ``Allow``)."""
    return sorted({m for m in ("GET", "POST") if _match(m, segments) is not None})


def _parse(route: _Route, query: str) -> dict[str, Any]:
    pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=False)
    accepted = {name for name, _kind, _default in route.params}
    seen: set[str] = set()
    out = {name: default for name, _kind, default in route.params}
    kinds = {name: kind for name, kind, _default in route.params}
    for name, raw in pairs:
        if name not in accepted:
            allowed = ", ".join(sorted(accepted)) or "none"
            raise InvalidRequestError(
                f"unknown query parameter '{name}' (this route takes: {allowed})"
            )
        if name in seen:
            raise InvalidRequestError(f"query parameter '{name}' is given twice")
        seen.add(name)
        kind = kinds[name]
        try:
            if kind == "int":
                out[name] = int(raw, 10) if len(raw) <= 9 else _too_long(name)
            elif kind == "float":
                number = float(raw)
                if not math.isfinite(number):  # float() takes "nan" and "inf"
                    raise ValueError
                out[name] = number
            elif kind == "pair":
                parts = raw.split(",")
                if len(parts) != 2 or not all(parts):
                    raise ValueError
                out[name] = parts
            else:
                if not raw:
                    raise ValueError
                out[name] = raw
        except ValueError:
            raise InvalidRequestError(
                f"query parameter '{name}' must be {_DESCRIBE[kind]}, got {raw[:50]!r}"
            ) from None
    return out


def _parse_body(route: _Route, raw: bytes) -> dict[str, Any]:
    """A POST body: one JSON object, only the route's keys, each well typed.

    ``null`` for an optional key is the same as leaving it out.
    """
    if not raw.strip():
        data: Any = {}
    else:
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            # RecursionError: `[[[[…` nested past the parser's stack is a bad
            # body, not a server bug (and must not print a traceback per call)
            raise InvalidRequestError("the request body is not valid JSON") from None
    if not isinstance(data, dict):
        raise InvalidRequestError("the request body must be a JSON object")
    accepted = {name: (kind, required) for name, kind, required in route.fields}
    unknown = sorted(set(data) - set(accepted))
    if unknown:
        allowed = ", ".join(sorted(accepted)) or "none"
        raise InvalidRequestError(
            f"unknown body key '{unknown[0][:50]}' (this route takes: {allowed})"
        )
    out: dict[str, Any] = {}
    for name, (kind, required) in accepted.items():
        value = data.get(name)
        if value is None:
            if required:
                raise InvalidRequestError(f"body key '{name}' is required")
            continue
        if kind == "str":
            ok = isinstance(value, str) and value != ""
        else:
            ok = isinstance(value, list) and all(isinstance(v, str) and v for v in value)
        if not ok:
            raise InvalidRequestError(f"body key '{name}' must be {_DESCRIBE[kind]}")
        out[name] = value
    return out


def _too_long(name: str) -> int:
    raise InvalidRequestError(f"query parameter '{name}' is too long")


_DESCRIBE = {
    "int": "an integer",
    "float": "a finite number",
    "pair": "two arm names separated by a comma",
    "str": "a non-empty string",
    "strlist": "a list of non-empty strings",
}


def _header(scope: Any, name: bytes) -> str | None:
    for key, value in scope.get("headers") or ():
        if key == name:
            return str(value.decode("latin-1")).strip()
    return None


def forged_reason(scope: Any) -> str | None:
    """Why a POST looks cross-site, or ``None`` when it may proceed (m17 D3)."""
    if not _header(scope, CSRF_HEADER):
        return "a write needs the X-Abk-Request header"
    content_type = (_header(scope, b"content-type") or "").split(";")[0].strip().lower()
    if content_type != "application/json":
        return "a write must be sent as Content-Type: application/json"
    site = _header(scope, b"sec-fetch-site")
    if site is not None and site.lower() != "same-origin":
        return f"a write from another site is refused (Sec-Fetch-Site: {site[:30]})"
    origin = _header(scope, b"origin")
    if origin is not None:
        hosts = {
            h.strip().lower()
            for h in (
                _header(scope, b"host") or "",
                *(_header(scope, b"x-forwarded-host") or "").split(","),
            )
            if h.strip()
        }
        netloc = urlsplit(origin).netloc.lower() if origin != "null" else ""
        if not netloc or netloc not in hosts:
            return f"a write from another origin is refused (Origin: {origin[:80]})"
    return None


class ApiV1:
    """The ``/api/v1`` ASGI handler; the gate has already checked the bearer."""

    def __init__(
        self,
        registry: ProjectRegistry,
        *,
        timeout: float,
        identity_header: bytes | None,
        admit: Callable[[str, str | None], None] | None,
        log: Callable[[str], None],
        inflight: Any = None,
        writes: Any = None,
    ) -> None:
        self._registry = registry
        self._inflight = inflight
        self._timeout = timeout
        self._identity_header = identity_header
        self._admit = admit
        self._log = log
        # The web's own copy of the write context: its actors are `via="web"`.
        self._writes = None if writes is None else dataclasses.replace(writes, via="web")

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        import anyio  # noqa: PLC0415 - an SDK dependency, present with the extra

        from abkit.serve.app import _read_bounded  # noqa: PLC0415

        method = scope.get("method")
        path = scope.get("path") or ""
        # `path` is already percent-decoded by the server; decoding it again
        # would turn `%252F` into `/`.
        segments = path[len(PREFIX) :].strip("/").split("/")
        if method not in ("GET", "POST"):
            allow = ", ".join(_methods_for(segments)) or "GET"
            await _send(send, 405, {"error": f"{method} is not served here"}, allow=allow)
            return
        found = _match(method, segments)
        if found is None:
            allowed = _methods_for(segments)
            if allowed:
                await _send(
                    send,
                    405,
                    {"error": f"{path} answers {' and '.join(allowed)} only"},
                    allow=", ".join(allowed),
                )
            else:
                await _send(send, 404, {"error": f"no route {path}"})
            return
        route, args = found
        body: dict[str, Any] = {}
        raw = b""
        if method == "POST":
            if self._writes is None:
                await _send(
                    send,
                    405,
                    {"error": "this server is read-only (it was started without --enable-writes)"},
                    allow="GET",
                )
                return
            forged = forged_reason(scope)
            if forged is not None:
                await _send(send, 403, {"error": forged})
                return
            buffered = await _read_bounded(receive, MAX_POST_BODY)
            if buffered is None:
                await _send(send, 413, {"error": f"request body over {MAX_POST_BODY} bytes"})
                return
            raw = buffered
        who = self._identity(scope)
        self._log(f"  [serve] {method} {path} actor={who or 'anonymous'}")
        cancelled = threading.Event() if method == "POST" else None
        deadline: Any = None
        try:
            params = _parse(route, scope.get("query_string", b"").decode("latin-1"))
            if method == "POST":
                body = _parse_body(route, raw)
            if route.warehouse_cost and self._admit is not None:
                self._admit(route.tool, who)
            if self._inflight is not None and not self._inflight.try_enter():
                raise BusyError(
                    "this server is busy (too many calls still running) — retry shortly"
                )
            call = _Call(
                registry=self._registry,
                handle=None,
                args=args,
                params=params,
                who=who,
                writes=self._writes,
                cancelled=cancelled,
                body=body,
            )
            work = functools.partial(self._work, route, call)
            with anyio.fail_after(self._timeout) as deadline:
                reply = await anyio.to_thread.run_sync(work, abandon_on_cancel=True)
        except TimeoutError as exc:
            if deadline is not None and deadline.cancel_called:
                if cancelled is not None:
                    # A WRITE: the abandoned thread may be past its last check;
                    # tell it to stop if it is not, and tell the caller the truth.
                    cancelled.set()
                    message = (
                        f"{route.tool} did not finish within {self._timeout:g}s — it MAY "
                        "already have taken effect: check the jobs list or the experiment's "
                        "source before retrying"
                    )
                    await _send(send, 504, {"error": message})
                    return
                message = f"{route.tool} did not finish within {self._timeout:g}s"
                await _send(send, 504, {"error": message + " — narrow the request"})
                return
            # A TimeoutError raised INSIDE the work (a driver's socket timeout)
            # is that call's own failure, not this door's deadline.
            await self._unexpected(send, exc)
            return
        except ControlError as exc:
            retry = {429: "60", 503: "5"}.get(exc.http_status)
            headers = {"retry-after": retry} if retry else {}
            await _send(send, exc.http_status, {"error": str(exc)}, **headers)
            return
        except Exception as exc:  # noqa: BLE001 — a server bug answers, never kills the app
            await self._unexpected(send, exc)
            return
        await _send(send, 200, reply)

    async def _unexpected(self, send: Any, exc: BaseException) -> None:
        traceback.print_exception(exc, file=sys.stderr)
        await _send(
            send, 500, {"error": f"internal error ({type(exc).__name__}) — see the server log"}
        )

    def _work(self, route: _Route, call: _Call) -> Any:
        try:
            # The project is ALWAYS named in the path (the web is
            # multi-project), so an unknown one is a 404, never "the only project".
            if "project" in call.args:
                call.handle = self._registry.get(call.args["project"])
            return route.run(call)
        finally:
            if self._inflight is not None:
                self._inflight.leave()  # by the THREAD: an abandoned one still counts

    def _identity(self, scope: Any) -> str | None:
        if self._identity_header is None:
            return None
        text = _header(scope, self._identity_header)
        return text or None


async def _send(send: Any, status: int, body: Any, **headers: str) -> None:
    payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    raw = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode()),
        (b"cache-control", b"no-store"),
        (b"x-content-type-options", b"nosniff"),
    ]
    raw += [(k.encode(), v.encode()) for k, v in headers.items()]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": payload})

"""``/api/v1`` — the hosted platform's read-only JSON API (m17 APP-4, D1).

The HTTP twin of the MCP read set, for the web (APP-8) and for scripts. Every
route is a GET over the SAME ``control.reads`` function the matching MCP tool
calls, so the two doors answer with the same data and the same refusals. The
project is always named in the path.

::

    GET /api/v1/projects                                       list_projects
    GET /api/v1/projects/{p}/experiments                       list_experiments
    GET /api/v1/projects/{p}/experiments/{e}                   get_experiment
    GET /api/v1/projects/{p}/experiments/{e}/readout           get_readout
    GET /api/v1/projects/{p}/experiments/{e}/series?metric=…   query_series
    GET /api/v1/projects/{p}/experiments/{e}/calibration       get_calibration
    GET /api/v1/projects/{p}/experiments/{e}/plan              plan_experiment
    GET /api/v1/projects/{p}/metrics                           list_metrics
    GET /api/v1/projects/{p}/metrics/{m}                       get_metric

**Nothing here writes**; any other method is 405. Drafts and candidate ranking
take a structured body, so they are MCP-only until the web needs them.

**Strict query strings** (detectkit's ``e1e41d7`` design). An unknown parameter,
a repeated one, or a malformed number is a 400 naming what the route accepts, so
a typo cannot silently fall back to a default. Errors are ``{"error": …}`` with
the control layer's status; a timeout is a 504; anything unexpected is a 500
naming only its type (the details go to the server log).
"""

from __future__ import annotations

import functools
import json
import math
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl

from abkit.control import BusyError, ControlError, InvalidRequestError, reads
from abkit.control.registry import ProjectRegistry

PREFIX = "/api/v1"

#: (name, kind, default). Kinds: "str", "int", "float", "pair".
_Param = tuple[str, str, Any]


@dataclass(frozen=True)
class _Route:
    pattern: tuple[str, ...]
    params: tuple[_Param, ...]
    run: Callable[..., Any]
    tool: str
    #: Renders metric SQL over a history window: under the planning budget.
    warehouse_cost: bool = False


_E = ("projects", "{project}", "experiments", "{experiment}")
_ROUTES: tuple[_Route, ...] = (
    _Route(("projects",), (), lambda r, h, a, p: r.list_projects(), "list_projects"),
    _Route(
        ("projects", "{project}", "experiments"),
        (),
        lambda r, h, a, p: reads.list_experiments(h),
        "list_experiments",
    ),
    _Route(_E, (), lambda r, h, a, p: reads.get_experiment(h, a["experiment"]), "get_experiment"),
    _Route(
        (*_E, "readout"),
        (),
        lambda r, h, a, p: reads.get_readout(h, a["experiment"]),
        "get_readout",
    ),
    _Route(
        (*_E, "series"),
        (("metric", "str", None), ("pair", "pair", None), ("limit", "int", 100)),
        lambda r, h, a, p: reads.query_series(
            h, a["experiment"], _required(p, "metric"), pair=p["pair"], limit=p["limit"]
        ),
        "query_series",
    ),
    _Route(
        (*_E, "calibration"),
        (),
        lambda r, h, a, p: reads.get_calibration(h, a["experiment"]),
        "get_calibration",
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
        ),
        lambda r, h, a, p: reads.plan_experiment(h, a["experiment"], **p),
        "plan_experiment",
        warehouse_cost=True,
    ),
    _Route(
        ("projects", "{project}", "metrics"),
        (),
        lambda r, h, a, p: reads.list_metrics(h),
        "list_metrics",
    ),
    _Route(
        ("projects", "{project}", "metrics", "{metric}"),
        (),
        lambda r, h, a, p: reads.get_metric(h, a["metric"]),
        "get_metric",
    ),
)


def _required(params: dict[str, Any], name: str) -> Any:
    if params.get(name) is None:
        raise InvalidRequestError(f"query parameter '{name}' is required")
    return params[name]


def _match(segments: list[str]) -> tuple[_Route, dict[str, str]] | None:
    for route in _ROUTES:
        if len(route.pattern) != len(segments):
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


def _too_long(name: str) -> int:
    raise InvalidRequestError(f"query parameter '{name}' is too long")


_DESCRIBE = {
    "int": "an integer",
    "float": "a finite number",
    "pair": "two arm names separated by a comma",
    "str": "a non-empty string",
}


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
    ) -> None:
        self._registry = registry
        self._inflight = inflight
        self._timeout = timeout
        self._identity_header = identity_header
        self._admit = admit
        self._log = log

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        import anyio  # noqa: PLC0415 - an SDK dependency, present with the extra

        if scope.get("method") != "GET":
            await _send(send, 405, {"error": "this API is read-only: GET only"}, allow="GET")
            return
        path = scope.get("path") or ""
        # `path` is already percent-decoded by the server; decoding it again
        # would turn `%252F` into `/`.
        segments = path[len(PREFIX) :].strip("/").split("/")
        found = _match(segments)
        if found is None:
            await _send(send, 404, {"error": f"no route {path}"})
            return
        route, args = found
        who = self._identity(scope)
        self._log(f"  [serve] GET {path} actor={who or 'anonymous'}")
        deadline: Any = None
        try:
            params = _parse(route, scope.get("query_string", b"").decode("latin-1"))
            if route.warehouse_cost and self._admit is not None:
                self._admit(route.tool, who)
            if self._inflight is not None and not self._inflight.try_enter():
                raise BusyError(
                    "this server is busy (too many calls still running) — retry shortly"
                )
            work = functools.partial(self._work, route, args, params)
            with anyio.fail_after(self._timeout) as deadline:
                body = await anyio.to_thread.run_sync(work, abandon_on_cancel=True)
        except TimeoutError as exc:
            if deadline is not None and deadline.cancel_called:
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
        await _send(send, 200, body)

    async def _unexpected(self, send: Any, exc: BaseException) -> None:
        traceback.print_exception(exc, file=sys.stderr)
        await _send(
            send, 500, {"error": f"internal error ({type(exc).__name__}) — see the server log"}
        )

    def _work(self, route: _Route, args: dict[str, str], params: dict[str, Any]) -> Any:
        try:
            return self._run(route, args, params)
        finally:
            if self._inflight is not None:
                self._inflight.leave()  # by the THREAD: an abandoned one still counts

    def _run(self, route: _Route, args: dict[str, str], params: dict[str, Any]) -> Any:
        # The project is ALWAYS named in the path (the web is multi-project),
        # so an unknown one is a 404, never "the only project".
        handle = self._registry.get(args["project"]) if "project" in args else None
        return route.run(self._registry, handle, args, params)

    def _identity(self, scope: Any) -> str | None:
        if self._identity_header is None:
            return None
        for name, value in scope.get("headers") or ():
            if name == self._identity_header:
                text = value.decode("latin-1").strip()
                return text or None
        return None


async def _send(send: Any, status: int, body: Any, **headers: str) -> None:
    payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    raw = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode()),
        (b"cache-control", b"no-store"),
    ]
    raw += [(k.encode(), v.encode()) for k, v in headers.items()]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": payload})

"""The ``abk serve`` ASGI app: ``/health``, ``/mcp``, ``/api/v1`` and the web, behind a gate.

One process, one address (m17 D1/D3). The web (``/`` and ``/report/…``)
joined in APP-8.

**The gate trusts the gateway, with one token per door.**
- ``ABK_SERVE_MCP_TOKEN`` opens ``/mcp`` and nothing else.
- ``ABK_SERVE_WEB_TOKEN`` opens ``/api/v1``, ``/`` and ``/report/…`` and
  nothing else.

A door without a configured token is closed (401). The scheme is matched
case-insensitively (``bearer``, ``Bearer``); the token is compared as bytes in
constant time. The DOOR is decided by which token matched, never by anything
the caller says, so a token leaked on one door cannot reach the other.

The gateway authenticates the PERSON and forwards them in a header the server
trusts. That is safe ONLY if nothing but the gateway can reach the service: run
it behind a network policy that admits the gateway alone (the deployment guide
says so first).

**Only the ``lifespan`` scope passes untouched.** A websocket — or any other
scope — is refused. detectkit's gate let every non-http scope through, which is
the hole m17 §7 item 1 names.

``/health`` takes no auth and touches no database: ``{status, version}``, and
nothing that names a project or a mode.
"""

from __future__ import annotations

import hmac
import json
import sys
from collections.abc import Awaitable, Callable, MutableMapping
from contextlib import asynccontextmanager
from typing import Any

from abkit import __version__
from abkit.control.registry import ProjectRegistry
from abkit.serve.api_v1 import PREFIX as API_PREFIX
from abkit.serve.api_v1 import ApiV1
from abkit.serve.budget import InflightLimit, PlanBudget
from abkit.serve.settings import ServeSettings
from abkit.serve.web import REPORT_PREFIX, ROOT_PATH, STATIC_PATHS, WebPages

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

MCP_PATH = "/mcp"


async def _send_json(send: Send, status: int, body: dict[str, Any], **headers: str) -> None:
    payload = json.dumps(body).encode("utf-8")
    raw = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    raw += [(k.encode(), v.encode()) for k, v in headers.items()]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": payload})


def bearer(headers: Any) -> bytes | None:
    """The token of an ``Authorization: Bearer <token>`` header, any scheme case."""
    for name, value in headers or ():
        if name == b"authorization":
            scheme, _, token = value.partition(b" ")
            if scheme.lower() == b"bearer" and token.strip():
                return token.strip()
            return None
    return None


class Gate:
    """The pure-ASGI front: which door a request is for, and whether it may enter."""

    def __init__(
        self,
        *,
        mcp: ASGIApp,
        api: ASGIApp,
        web: ASGIApp | None = None,
        mcp_token: str | None,
        web_token: str | None,
        open_doors: bool = False,
        mcp_identity_header: bytes | None = None,
        web_identity_header: bytes | None = None,
        max_body: int = 1_000_000,
    ) -> None:
        self._mcp = mcp
        self._api = api
        self._web = web
        self._mcp_token = mcp_token.encode() if mcp_token else None
        self._web_token = web_token.encode() if web_token else None
        self._open = open_doors  # --insecure-no-auth on loopback
        self._identity = {"mcp": mcp_identity_header, "api": web_identity_header}
        self._max_body = max_body

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope.get("type")
        if kind == "lifespan":
            await self._mcp(scope, receive, send)
            return
        if kind != "http":
            # A websocket (or anything else) never reaches a door. For a
            # websocket the ASGI way to refuse is closing it before accepting.
            if kind == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        path = scope.get("path") or ""
        if path == "/health":
            await _send_json(send, 200, {"status": "ok", "version": __version__})
            return
        if path == MCP_PATH or path.startswith(MCP_PATH + "/"):
            name, door, expected = "mcp", self._mcp, self._mcp_token
        elif path == API_PREFIX or path.startswith(API_PREFIX + "/"):
            name, door, expected = "api", self._api, self._web_token
        elif self._web is not None and (
            path == ROOT_PATH or path in STATIC_PATHS or path.startswith(REPORT_PREFIX)
        ):
            # the web door: the SAME token and identity header as /api/v1
            name, door, expected = "api", self._web, self._web_token
        else:
            await _send_json(send, 404, {"error": f"no route {path}"})
            return
        if not self._open:
            got = bearer(scope.get("headers"))
            if expected is None or got is None or not hmac.compare_digest(got, expected):
                await _send_json(
                    send,
                    401,
                    {"error": "unauthorized: a valid bearer token for this door is required"},
                    **{"www-authenticate": 'Bearer realm="abkit"'},
                )
                return
        header = self._identity[name]
        if header is not None:
            copies = sum(1 for key, _value in scope.get("headers") or () if key == header)
            if copies > 1:
                # The gateway must REPLACE a client's copy of the identity
                # header, never append to it; two copies mean one came from the
                # caller, and choosing either would let the caller pick who they are.
                await _send_json(send, 400, {"error": "the identity header appears more than once"})
                return
        if name == "mcp":
            if scope.get("method") != "POST":
                # Stateless: no server-initiated stream (GET) and no session to
                # end (DELETE). A GET left open is one held connection per
                # agent session, for nothing.
                await _send_json(
                    send, 405, {"error": "this MCP endpoint is stateless: POST only"}, allow="POST"
                )
                return
            buffered = await _read_bounded(receive, self._max_body)
            if buffered is None:
                await _send_json(send, 413, {"error": f"request body over {self._max_body} bytes"})
                return
            receive = _replay(buffered)
        await door(scope, receive, send)


async def _read_bounded(receive: Receive, limit: int) -> bytes | None:
    """The whole request body, or ``None`` past *limit* bytes (chunked or not)."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return b"".join(chunks)
        body = message.get("body", b"")
        size += len(body)
        if size > limit:
            return None
        chunks.append(body)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _replay(body: bytes) -> Receive:
    """A ``receive`` that hands the buffered body over once, then waits."""
    sent = False

    async def receive() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    return receive


def _identity_reader(header: bytes | None) -> Callable[[], str | None]:
    """The MCP door's identity, read off the CURRENT request's headers."""

    def identity() -> str | None:
        if header is None:
            return None
        from mcp.server.lowlevel.server import request_ctx  # noqa: PLC0415

        try:
            request = request_ctx.get().request
        except LookupError:
            return None
        headers = getattr(request, "headers", None)
        value = headers.get(header.decode("latin-1")) if headers is not None else None
        return (value.strip() or None) if isinstance(value, str) else None

    return identity


def build_app(
    registry: ProjectRegistry,
    settings: ServeSettings,
    *,
    log: Callable[[str], None] | None = None,
    writes: Any = None,
    refresher: Any = None,
) -> ASGIApp:
    """The whole ``abk serve`` app (an ASGI callable).

    *writes* (a ``WriteContext`` from ``serve.projects.enable_writes``) adds the
    write set to ``/mcp`` and the POST routes to ``/api/v1`` (the web's).
    *refresher* (``serve.projects.build_refresher``) runs the
    ``--checkout-refresh`` loop for the app's lifetime.
    """
    from mcp.server.transport_security import TransportSecuritySettings  # noqa: PLC0415

    from abkit.mcp.server import CallPolicy, build_server  # noqa: PLC0415

    emit = log or (lambda line: print(line, file=sys.stderr, flush=True))
    budget = PlanBudget(settings.plan_budget, settings.anon_plan_budget)
    inflight = InflightLimit(settings.max_inflight)
    server = build_server(
        registry,
        door="hosted",
        policy=CallPolicy(
            timeout=settings.tool_timeout,
            identity=_identity_reader(ServeSettings.header_key(settings.mcp_identity_header)),
            admit=budget.admit,
            log=emit,
            inflight=inflight,
        ),
        writes=writes,
        stateless_http=True,
        json_response=True,
        streamable_http_path=MCP_PATH,
        # The gateway reaches the service under its own host name; the bearer,
        # not a Host allowlist, is what guards the endpoint.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    inner = server.streamable_http_app()
    original = inner.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: Any) -> Any:
        from abkit.loaders.query_template import bound_every_render  # noqa: PLC0415

        if refresher is not None and settings.checkout_refresh is not None:
            refresher.start(settings.checkout_refresh)
        try:
            # No SQL template renders in this process for the app's lifetime:
            # a proposal can land a template that is cheap under the
            # validation fixture and explodes under real built-ins (a report,
            # a plan, get_unit_query). Every render runs in a bounded child.
            with bound_every_render():
                async with original(app) as state:
                    yield state
        finally:
            if refresher is not None:
                refresher.stop()
            registry.close()
            for store in writes.stores.values() if writes is not None else ():
                try:
                    store.close()
                except Exception:  # noqa: BLE001 - shutdown is best effort
                    pass

    inner.router.lifespan_context = lifespan
    api = ApiV1(
        registry,
        timeout=settings.tool_timeout,
        identity_header=ServeSettings.header_key(settings.web_identity_header),
        admit=budget.admit,
        log=emit,
        inflight=inflight,
        writes=writes,
    )
    web = WebPages(
        registry,
        timeout=settings.tool_timeout,
        log=emit,
        inflight=inflight,
        identity_header=ServeSettings.header_key(settings.web_identity_header),
        admit=budget.admit,
    )
    return Gate(
        mcp=inner,
        api=api,
        web=web,
        mcp_token=settings.mcp_token,
        web_token=settings.web_token,
        open_doors=settings.insecure_no_auth,
        mcp_identity_header=ServeSettings.header_key(settings.mcp_identity_header),
        web_identity_header=ServeSettings.header_key(settings.web_identity_header),
        max_body=settings.max_body,
    )

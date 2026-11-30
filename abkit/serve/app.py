"""The ``abk serve`` ASGI app: ``/health``, ``/mcp`` and ``/api/v1``, behind a gate.

One process, one address (m17 D1/D3). The web (``/``) joins in APP-8.

**The gate trusts the gateway, with one token per door.**
- ``ABK_SERVE_MCP_TOKEN`` opens ``/mcp`` and nothing else.
- ``ABK_SERVE_WEB_TOKEN`` opens ``/api/v1`` (and, from APP-8, ``/``) and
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
from abkit.serve.budget import PlanBudget
from abkit.serve.settings import ServeSettings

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
        mcp_token: str | None,
        web_token: str | None,
        open_doors: bool = False,
    ) -> None:
        self._mcp = mcp
        self._api = api
        self._mcp_token = mcp_token.encode() if mcp_token else None
        self._web_token = web_token.encode() if web_token else None
        self._open = open_doors  # --insecure-no-auth on loopback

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
            door, expected = self._mcp, self._mcp_token
        elif path == API_PREFIX or path.startswith(API_PREFIX + "/"):
            door, expected = self._api, self._web_token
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
        await door(scope, receive, send)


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
) -> ASGIApp:
    """The whole ``abk serve`` app (an ASGI callable)."""
    from mcp.server.transport_security import TransportSecuritySettings  # noqa: PLC0415

    from abkit.mcp.server import CallPolicy, build_server  # noqa: PLC0415

    emit = log or (lambda line: print(line, file=sys.stderr, flush=True))
    budget = PlanBudget(settings.plan_budget, settings.anon_plan_budget)
    server = build_server(
        registry,
        door="hosted",
        policy=CallPolicy(
            timeout=settings.tool_timeout,
            identity=_identity_reader(ServeSettings.header_key(settings.mcp_identity_header)),
            admit=budget.admit,
            log=emit,
        ),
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
        try:
            async with original(app) as state:
                yield state
        finally:
            registry.close()

    inner.router.lifespan_context = lifespan
    api = ApiV1(
        registry,
        timeout=settings.tool_timeout,
        identity_header=ServeSettings.header_key(settings.web_identity_header),
        admit=budget.admit,
        log=emit,
    )
    return Gate(
        mcp=inner,
        api=api,
        mcp_token=settings.mcp_token,
        web_token=settings.web_token,
        open_doors=settings.insecure_no_auth,
    )

"""Run ``abk serve``: probe the extra, open the projects, serve with Uvicorn."""

from __future__ import annotations

import sys
from collections.abc import Callable

from abkit.serve.errors import ServeDependencyMissing
from abkit.serve.settings import ServeSettings


def _uvicorn_run() -> Callable[..., None]:
    try:
        import uvicorn  # noqa: PLC0415
    except ImportError as exc:
        raise ServeDependencyMissing(
            "abk serve needs the serve extra — install it: pip install 'ab-analysis-kit[serve]'"
        ) from exc
    return uvicorn.run


def run_serve(settings: ServeSettings, *, echo: Callable[[str], None] | None = None) -> None:
    """Serve until SIGINT/SIGTERM. Raises :class:`ServeError` when it cannot start.

    The extra is probed FIRST, before any project or database is opened.
    """
    from abkit.mcp.errors import McpDependencyMissing  # noqa: PLC0415
    from abkit.mcp.server import fastmcp_class  # noqa: PLC0415

    say = echo or (lambda line: print(line, file=sys.stderr, flush=True))
    try:
        fastmcp_class()
    except McpDependencyMissing as exc:
        raise ServeDependencyMissing(
            "abk serve needs the serve extra — install it: pip install 'ab-analysis-kit[serve]'"
        ) from exc
    run = _uvicorn_run()

    from abkit.serve.app import build_app  # noqa: PLC0415
    from abkit.serve.projects import (  # noqa: PLC0415
        build_refresher,
        enable_writes,
        open_projects,
    )

    registry = open_projects(settings)
    refresher = build_refresher(registry, settings, say)
    writes = (
        enable_writes(registry, settings, say, refresher=refresher)
        if settings.enable_writes
        else None
    )
    app = build_app(registry, settings, log=say, writes=writes, refresher=refresher)
    doors = [
        name
        for name, token in (("/mcp", settings.mcp_token), ("/api/v1", settings.web_token))
        if token or settings.insecure_no_auth
    ]
    say(
        f"abk serve: http://{settings.host}:{settings.port}  open doors: {' '.join(doors)}  "
        f"/health  {'WRITES ENABLED' if writes is not None else 'read-only'}  "
        + (f"config_writes={settings.config_writes}  " if settings.config_writes else "")
        + (
            f"checkout_refresh={settings.checkout_refresh:g}s  "
            if settings.checkout_refresh
            else ""
        )
        + f"projects={','.join(registry.names)}  "
        f"auth={'none (insecure, loopback only)' if settings.insecure_no_auth else 'bearer per door'}  "
        f"tool_timeout={settings.tool_timeout:g}s  db_pool={settings.db_pool}"
    )
    run(app, host=settings.host, port=settings.port, log_level="warning", lifespan="on")

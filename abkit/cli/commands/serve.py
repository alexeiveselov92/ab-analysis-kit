"""``abk serve`` — the hosted door (m17 APP-4); the logic is ``abkit.serve``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click


def run_serve_command(**options: Any) -> None:
    from abkit.control.checkout import parse_interval_seconds
    from abkit.serve.errors import ServeError
    from abkit.serve.server import run_serve
    from abkit.serve.settings import (
        CONFIRM_SECRET_ENV,
        GIT_TOKEN_ENV,
        MCP_TOKEN_ENV,
        SETTINGS_SECRET_ENV,
        WEB_TOKEN_ENV,
        ServeSettings,
        token_from_env,
    )

    refresh = options.pop("checkout_refresh", None)
    try:
        options["checkout_refresh"] = None if refresh is None else parse_interval_seconds(refresh)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--checkout-refresh") from exc
    raw = options.pop("projects")
    # ABK_SERVE_PROJECTS arrives as ONE space-separated string; flags arrive split.
    paths = [part for item in raw for part in item.split()]
    try:
        settings = ServeSettings(
            projects=tuple(Path(path) for path in paths),
            mcp_token=token_from_env(MCP_TOKEN_ENV),
            web_token=token_from_env(WEB_TOKEN_ENV),
            settings_secret=token_from_env(SETTINGS_SECRET_ENV),
            confirm_secret=token_from_env(CONFIRM_SECRET_ENV),
            git_token=token_from_env(GIT_TOKEN_ENV),
            **options,
        )
        run_serve(settings)
    except ServeError as exc:
        raise click.ClickException(str(exc)) from exc

"""Open the configured projects for ``abk serve`` — read-only, bounded, fail fast.

Each root opens through ``control.load_project``:
- read-only: a door never issues DDL (APP-3);
- a pool of ``--db-pool`` connections, each with a server-side statement timeout
  no longer than ``--tool-timeout`` (D12);
- the door's planning limits;
- error text withheld unless ``--expose-sql`` (off by default on a hosted door);
- the settings-signing key, when ``ABK_SERVE_SETTINGS_SECRET`` is set.

Start-up fails on the first project that will not open, rather than serving
half a platform.
"""

from __future__ import annotations

from abkit.control import ControlError, ProjectHandle, ProjectRegistry, load_project
from abkit.serve.errors import ServeError
from abkit.serve.settings import ServeSettings


def open_projects(settings: ServeSettings) -> ProjectRegistry:
    from abkit.planning import PlanLimits

    limits = PlanLimits(
        max_history_days=settings.max_history_days,
        max_candidates=settings.max_candidates,
        max_looks=settings.max_looks,
        max_comparisons=settings.max_comparisons,
        expose_errors=False,
    )
    handles: list[ProjectHandle] = []
    try:
        for path in settings.projects:
            root = path.expanduser().resolve()
            try:
                handle = load_project(
                    root,
                    selectors=settings.select,
                    excludes=settings.exclude,
                    profile=settings.profile,
                    pool_size=settings.db_pool,
                    statement_timeout=settings.tool_timeout,
                )
            except ControlError as exc:
                raise ServeError(f"project {root}: {exc}") from exc
            handle.plan_limits = limits
            handle.expose_sql = settings.expose_sql
            # --expose-sql answers get_unit_query; it never un-redacts errors here
            handle.expose_errors = False
            handle.settings_secret = (
                settings.settings_secret.encode("utf-8") if settings.settings_secret else None
            )
            handle.pool_wait = False  # a full pool answers "busy" at once (D12)
            handles.append(handle)
        try:
            return ProjectRegistry(handles)
        except ControlError as exc:
            raise ServeError(str(exc)) from exc
    except ServeError:
        for handle in handles:
            handle.close()
        raise

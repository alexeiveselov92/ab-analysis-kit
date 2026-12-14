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

from typing import Any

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
        if settings.public_url is not None:
            from urllib.parse import quote

            for handle in handles:
                # The web opens the default project unless ?project= names another.
                handle.web_url = (
                    settings.public_url
                    + "/"
                    + (f"?project={quote(handle.name, safe='')}" if len(handles) > 1 else "")
                )
        try:
            return ProjectRegistry(handles)
        except ControlError as exc:
            raise ServeError(str(exc)) from exc
    except ServeError:
        for handle in handles:
            handle.close()
        raise


def enable_writes(
    registry: ProjectRegistry, settings: ServeSettings, log: Any, refresher: Any = None
) -> Any:
    """Turn on the write set (APP-5): stores, recorded jobs, the audit sink.

    Per project:
    - a :class:`~abkit.control.platform.PlatformStore` on its OWN, writable
      connection (the read pool stays DDL-free), and the platform tables created
      — fail fast here, never on the first write;
    - a job registry whose PUMP threads write each job's record (one writer per
      job, m17 D13), with 16-byte ids and ``ABK_RESULT_LINE=1`` in every child;
    - ``on_action`` → the audit log. A sink failure is LOGGED (the action itself
      already happened, so it is not raised at the caller).
    """
    from abkit.control.confirm import Confirmer
    from abkit.control.platform import JobRecorder, PlatformStore
    from abkit.control.roles import RoleBook
    from abkit.control.writes import WriteContext
    from abkit.tuning.jobs import JobManager

    assert settings.confirm_secret is not None  # ServeSettings enforces it
    roles = RoleBook.from_env()
    if roles.empty:
        log(
            "  [serve] --enable-writes: no ABK_SERVE_ANALYSTS / _OPERATORS / _ADMINS — "
            "every write will be denied"
        )
    stores: dict[str, PlatformStore] = {}
    for handle in registry.handles:
        if handle.profiles is None:
            raise ServeError(
                f"project {handle.name!r} has no profiles.yml — writes need a database"
            )
        profiles, profile = handle.profiles, handle.profile_name

        def factory(profiles: Any = profiles, profile: Any = profile) -> Any:
            manager = profiles.create_manager(profile)
            # the store's connection is bounded like the read pool's (D12): a
            # hung warehouse must not park a pump thread or the guard forever
            try:
                manager.set_statement_timeout(settings.tool_timeout)
            except Exception:  # noqa: BLE001 - APP-4 warns about this backend at open
                pass
            return manager

        store = PlatformStore(handle.name, factory)
        try:
            store.ensure_tables()
        except Exception as exc:  # noqa: BLE001 - a start-up failure, named
            raise ServeError(
                f"project {handle.name!r}: could not create the platform tables "
                f"({type(exc).__name__}: {exc})"
            ) from exc
        recorder = JobRecorder(store, log)
        handle.jobs.shutdown()
        handle.jobs = JobManager(
            id_bytes=16, env_extra={"ABK_RESULT_LINE": "1"}, **recorder.hooks()
        )
        handle.on_action = _audit_sink(store, log)
        stores[handle.name] = store

    from abkit.control import commands

    config_store: Any = None
    if settings.config_writes == "local":
        from abkit.control.proposals import LocalStore

        config_store = LocalStore()
    elif settings.config_writes == "pr":
        config_store = build_github_store(registry, settings, log)
    return WriteContext(
        roles=roles,
        confirmer=Confirmer(settings.confirm_secret.encode("utf-8")),
        prefix=commands.CLI_PREFIX,
        stores=stores,
        config_store=config_store,
        refresher=refresher,
    )


def build_github_store(registry: ProjectRegistry, settings: ServeSettings, log: Any) -> Any:
    """``--config-writes pr``'s store, with every project placed in the repository.

    A project's place is its root's path inside the checkout it is served from,
    so a project that is not in a checkout is refused here: its pull requests
    would have nowhere to land on this server.
    """
    from abkit.control.checkout import GitError, repository_root
    from abkit.control.forge import GitHubStore

    assert settings.git_repo is not None and settings.git_token is not None
    prefixes: dict[str, str] = {}
    for handle in registry.handles:
        try:
            work_tree = repository_root(handle.project_root)
        except GitError as exc:
            raise ServeError(
                f"project {handle.name!r}: git cannot read its checkout ({exc})"
            ) from exc
        if work_tree is None:
            raise ServeError(
                f"project {handle.name!r} is not in a git checkout: --config-writes pr "
                f"opens pull requests on {settings.git_repo}, and serves a clone of it"
            )
        prefixes[handle.name] = handle.project_root.resolve().relative_to(work_tree).as_posix()
        if prefixes[handle.name] == ".":
            prefixes[handle.name] = ""
        origin = _origin_url(work_tree)
        if origin is None or not _names_repo(origin, settings.git_repo):
            # a warning, not a refusal: a mirror or an internal host can serve
            # the same repository under another URL
            log(
                f"  [serve] ⚠ project {handle.name!r}: its checkout's origin "
                f"({origin or 'none'}) does not look like {settings.git_repo} — merged "
                "pull requests reach this server only if it pulls from that repository"
            )
    try:
        return GitHubStore(
            repo=settings.git_repo,
            token=settings.git_token,
            api_url=settings.git_api_url,
            prefixes=prefixes,
            log=log,
            timeout=max(1.0, min(20.0, settings.tool_timeout / 4)),
        )
    except ControlError as exc:
        raise ServeError(str(exc)) from exc


def _origin_url(work_tree: Any) -> str | None:
    from abkit.control.checkout import GitError, _git

    try:
        url = _git(work_tree, "config", "--get", "remote.origin.url", timeout=10.0, check=False)
    except GitError:
        return None
    return url or None


def _names_repo(url: str, repo: str) -> bool:
    """Whether a remote URL (https, ssh or scp-style) points at OWNER/NAME."""
    tail = url.rstrip("/").removesuffix(".git").replace(":", "/").lower()
    return tail.endswith("/" + repo.lower())


def build_refresher(registry: ProjectRegistry, settings: ServeSettings, log: Any) -> Any:
    """The server's one checkout refresher (D15): ``refresh_project`` and, with
    ``--checkout-refresh``, the background loop. git gets most of a call's
    budget, so an on-demand refresh answers before the door's own deadline."""
    from abkit.control.checkout import CheckoutRefresher

    refresher = CheckoutRefresher(registry, log, git_timeout=max(1.0, settings.tool_timeout * 0.9))
    refresher.prime()
    return refresher


def _audit_sink(store: Any, log: Any) -> Any:
    def sink(event: Any) -> None:
        try:
            store.audit(event)
        except Exception as exc:  # noqa: BLE001 - never silent, never fatal
            log(
                f"  [serve] AUDIT WRITE FAILED for {event.action} by "
                f"{event.actor.identity or 'anonymous'}: {type(exc).__name__}: {exc}"
            )

    return sink

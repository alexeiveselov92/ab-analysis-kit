"""One abkit project as the control layer sees it (m17 APP-1, D12).

A :class:`ProjectHandle` bundles everything a query or an action needs about
one project:
- its root and config;
- the served experiment selection and the metric configs;
- a :class:`DbPool` of ``(manager, InternalTablesManager)`` pairs;
- the job registry;
- the door's wording (:class:`DoorWording`).

Every query and action takes a handle explicitly instead of reading a server's
globals. That is what makes the layer project-aware: the hosted ``abk serve``
holds several handles (:class:`~abkit.control.registry.ProjectRegistry`), while
``abk dashboard`` and ``abk mcp`` each hold one.

Two constructors, for two doors:

* :func:`load_project` opens a project from an explicit root, for ``abk mcp`` /
  ``abk serve``. It opens no connection and runs no DDL: the pool connects on
  a slot's first checkout. That FIRST checkout builds a manager, and the
  ClickHouse and PostgreSQL managers create their database/schema if missing
  (``CREATE … IF NOT EXISTS``) — pre-existing manager behaviour. On a
  read-only role it surfaces as a :class:`NotReadyError`, and a read-only
  manager mode is APP-4's to add.
* :meth:`ProjectHandle.for_dashboard` wraps what ``abk dashboard`` already
  opened. The pool is ONE pair guarded by the server's own ``db_lock``, so the
  dashboard's lock tests keep their meaning (D12, review #14).

Tuning-package imports are deferred to call time on purpose. ``abkit.tuning``'s
``__init__`` imports the dashboard server, which imports this package, so a
module-level import here would make ``import abkit.control`` circular whenever
it is the FIRST abkit import (an ``abk serve`` process).
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from abkit.control.errors import BusyError, InvalidRequestError, NotReadyError

if TYPE_CHECKING:
    from abkit.config.experiment_config import ExperimentConfig
    from abkit.config.metric_config import MetricConfig
    from abkit.config.profile import ProfilesConfig
    from abkit.config.project_config import ProjectConfig
    from abkit.control.actions import ActionEvent
    from abkit.database.internal_tables import InternalTablesManager
    from abkit.database.manager import BaseDatabaseManager
    from abkit.tuning.jobs import JobManager

ExperimentEntry = tuple[Path, "ExperimentConfig"]


@dataclass(frozen=True)
class DoorWording:
    """The phrases a refusal uses to name the door it is answered through.

    The layer's messages are shared by every door, but "press Reload configs"
    is a dashboard button an MCP caller does not have. Each door supplies its
    own phrasing here. The dashboard's is :data:`DASHBOARD_WORDING`, byte for
    byte what its replies always said (its tests pin the text).
    """

    #: How ``require_experiment`` names what is served.
    scope: str
    #: How a duplicated-name refusal names the selection.
    duplicate_scope: str
    #: After "— ": the served selection is older than the files on disk.
    stale_selection: str
    #: After "— ": a reload failed and the previous selection is still served.
    kept_selection: str
    #: Before ", so this no-copy experiment's SRM chip shows ZERO …".
    no_manager: str
    #: After "— ": what to do about an experiment created outside the selection.
    widen_selection: str


DASHBOARD_WORDING = DoorWording(
    scope="dashboard's selection",
    duplicate_scope="dashboard selection",
    stale_selection=(
        "this page's selection is older than the files; press Reload configs "
        "(or POST /api/reload) to re-read them"
    ),
    kept_selection="this page still shows the previous selection; fix the config and press "
    "Reload configs",
    no_manager="the dashboard was started without a database manager",
    widen_selection=("restart `abk dashboard` without the --select/--exclude that filters it out"),
)

GENERIC_WORDING = DoorWording(
    scope="project's selection",
    duplicate_scope="project selection",
    stale_selection=(
        "the served selection is older than the files; reload the project's configs "
        "to re-read them"
    ),
    kept_selection="the previous selection is still served; fix the config and reload the "
    "project's configs",
    no_manager="this project was opened without a database manager",
    widen_selection="widen the server's --select/--exclude for this project to serve it",
)


@dataclass
class DbSlot:
    """One pooled connection: the raw manager and the internal-tables wrapper.

    ``manager`` may be ``None`` only in the dashboard's degraded shape: a
    caller that handed it tables alone. The report route then says so in its
    own warnings.
    """

    tables: InternalTablesManager
    manager: BaseDatabaseManager | None


class _Slot:
    """A pool member: its lock, and either an open pair or a factory for one."""

    def __init__(
        self,
        lock: threading.Lock,
        *,
        opened: DbSlot | None = None,
        factory: Callable[[], DbSlot] | None = None,
    ) -> None:
        self.lock = lock
        self.opened = opened
        self.factory = factory


#: How long a waiting checkout sleeps between scans of the slots. A release
#: through the pool wakes waiters at once; the poll only bounds the wait when
#: a slot's lock is released by someone else (the dashboard's ``db_lock`` is
#: also taken directly by its tests).
_WAIT_POLL_SECONDS = 0.05


class DbPool:
    """K ``(manager, InternalTablesManager)`` pairs, one thread per pair (D12).

    One DB-API connection is not thread-safe, and an ``InternalTablesManager``
    carries per-instance state: the monotonic ``next_version_ts`` source, lock
    ownership, and the insert path's PK/version registration. So a pair is
    never shared between two concurrent calls, and a pool is K distinct pairs
    rather than K threads on one.

    ``checkout(wait=True)`` blocks until ANY slot frees: the dashboard's row
    fills queue behind a slow report render, as they always have.
    ``wait=False`` answers "busy" at once with a
    :class:`~abkit.control.errors.ConflictError`. That is the hosted server's
    shape, where a request must never hold a gateway route waiting on a
    connection.

    Deferred to APP-4: the per-connection statement timeout and the eviction of
    a pair whose thread outlived its call. Both need ``abk serve``'s
    ``--tool-timeout``, which does not exist yet.
    """

    def __init__(self, slots: Sequence[_Slot]) -> None:
        if not slots:
            raise ValueError("a pool needs at least one slot")
        self._slots = list(slots)
        self._open_lock = threading.Lock()
        self._freed = threading.Condition()
        self._closed = False
        self._evict_after: float | None = None

    @classmethod
    def single(
        cls,
        tables: InternalTablesManager,
        manager: BaseDatabaseManager | None,
        lock: threading.Lock,
    ) -> DbPool:
        """The dashboard's pool: the pair it already opened, under its ``db_lock``."""
        return cls([_Slot(lock, opened=DbSlot(tables=tables, manager=manager))])

    @classmethod
    def lazy(
        cls, factory: Callable[[], DbSlot], size: int, *, evict_after: float | None = None
    ) -> DbPool:
        """*size* pairs, each opened by *factory* on its first checkout.

        *evict_after* (seconds): a pair held longer than this is closed when it
        comes back, and reopened on its next checkout. A call that outlived its
        timeout that much left the connection in a state nobody should inherit
        — a half-read result, a session the server may be about to kill (D12).
        """
        if size < 1:
            raise ValueError(f"pool size must be at least 1, got {size}")
        pool = cls([_Slot(threading.Lock(), factory=factory) for _ in range(size)])
        pool._evict_after = evict_after
        return pool

    @property
    def size(self) -> int:
        return len(self._slots)

    @contextmanager
    def checkout(self, *, wait: bool = True) -> Iterator[DbSlot]:
        """Hold one pair for the duration of the ``with`` block."""
        slot = self._acquire(wait=wait)
        started = time.monotonic()
        try:
            yield self._open(slot)
        finally:
            held = time.monotonic() - started
            if self._evict_after is not None and held > self._evict_after:
                self._close_slot(slot)
            if self._closed:
                # Closed while this call held it: close it now, on the way out,
                # rather than under a thread that is still using it.
                self._close_slot(slot)
            slot.lock.release()
            with self._freed:
                self._freed.notify()

    def _acquire(self, *, wait: bool) -> _Slot:
        while True:
            if self._closed:
                raise NotReadyError("this project's connections are closed (shutting down)")
            for slot in self._slots:
                if slot.lock.acquire(blocking=False):
                    if self._closed:
                        slot.lock.release()
                        break
                    return slot
            else:
                if not wait:
                    raise BusyError(
                        f"every database connection of this project is busy "
                        f"({self.size} in use) — retry shortly"
                    )
                # Wait for ANY slot, not one chosen in advance: blocking on a
                # fixed slot would starve a waiter while another slot sits free.
                with self._freed:
                    self._freed.wait(timeout=_WAIT_POLL_SECONDS)

    def _open(self, slot: _Slot) -> DbSlot:
        # The slot's own lock is held, so no other thread can be opening THIS
        # slot; `_open_lock` only keeps two slots' factories from racing a
        # driver that is not safe to initialize concurrently.
        if slot.opened is None:
            assert slot.factory is not None
            with self._open_lock:
                slot.opened = slot.factory()
        return slot.opened

    def _close_slot(self, slot: _Slot) -> None:
        opened, slot.opened = slot.opened, None
        if opened is None or opened.manager is None:
            return
        try:
            opened.manager.close()
        except Exception:  # noqa: BLE001 — shutdown must not raise
            pass

    def close(self) -> None:
        """Close every connection and refuse further checkouts (shutdown).

        An idle slot is closed here. A slot a call still holds is closed by
        that call on its way out, so no connection is closed under a thread
        that is using it. The pool is not reusable afterwards.
        """
        self._closed = True
        for slot in self._slots:
            if slot.lock.acquire(blocking=False):
                try:
                    self._close_slot(slot)
                finally:
                    slot.lock.release()
        with self._freed:
            self._freed.notify_all()


@dataclass
class ProjectHandle:
    """Everything a control-layer call needs about one project.

    The served selection, its by-name index and the metric configs are read
    and written ONLY under :attr:`selection_lock`, an ``RLock``. A reader
    taking two of them across a reload would otherwise look up a config the
    other no longer has (the explore session's ``cache_lock`` discipline).

    ``pool`` is ``None`` when the project was opened without ``profiles.yml``.
    Every database question then raises
    :class:`~abkit.control.errors.NotReadyError` (:meth:`require_pool`).
    ``on_action`` receives one :class:`~abkit.control.actions.ActionEvent` per
    action ATTEMPT (success, refusal or error). It is the seam APP-5's audit
    log plugs into.
    ``on_selection_installed`` runs INSIDE the selection lock after a reload
    installs a new selection; the dashboard re-bakes its page there, so the
    page and the index can never disagree.
    """

    project_root: Path
    project: ProjectConfig
    profile_name: str | None
    pool: DbPool | None
    jobs: JobManager
    selectors: tuple[str, ...] = ()
    excludes: tuple[str, ...] = ()
    profiles: ProfilesConfig | None = None
    wording: DoorWording = GENERIC_WORDING
    #: The door's bounds on a planning call (``abkit.planning.PlanLimits``);
    #: ``None`` is unbounded — a local tool. A hosted door sets them (m17 D12).
    plan_limits: Any = None
    #: Whether metric SQL may appear in a reply (m17 §3 `--expose-sql`). Off by
    #: default: a metric's query names tables and filters a reader may not
    #: have been meant to see.
    expose_sql: bool = False
    #: Whether a read WAITS for a free connection (a local tool) or answers
    #: "busy" at once (the hosted door, D12). A hosted call that waited would
    #: park its worker thread in the pool past its own timeout, then run a
    #: query nobody is waiting for.
    pool_wait: bool = True
    #: The HMAC key the door signs method settings with (m17 D8). ``None``: this
    #: door signs nothing and cannot verify — the stdio door, a laptop. Only a
    #: server may hold it; ``repr`` never shows it.
    settings_secret: bytes | None = field(default=None, repr=False)
    #: Whether an underlying error's text (a driver message, a SQL fragment, a
    #: server path) may reach a reply. ``None`` follows ``expose_sql`` — the
    #: stdio door's one switch; the hosted door pins it ``False``, so turning on
    #: SQL for get_unit_query never un-redacts every reader's errors.
    expose_errors: bool | None = None
    #: The web page that shows THIS project (``abk serve --public-url``, with
    #: ``?project=`` when the server serves several), or None where there is no
    #: web (stdio ``abk mcp``). Replies carry ``url`` links built on it, so an
    #: agent can hand a person the page instead of telling them there is none.
    web_url: str | None = None

    @property
    def errors_exposed(self) -> bool:
        return self.expose_sql if self.expose_errors is None else self.expose_errors

    on_action: Callable[[ActionEvent], None] | None = None
    on_selection_installed: Callable[[], None] | None = None
    selection_lock: threading.RLock = field(default_factory=threading.RLock)
    #: Serializes the editor's writes end to end (see ``actions._edit``). Not
    #: the pipeline lock — nothing outside this process can see it.
    editor_lock: threading.Lock = field(default_factory=threading.Lock)
    _experiments: list[ExperimentEntry] = field(default_factory=list)
    _by_name: dict[str, ExperimentEntry] = field(default_factory=dict)
    _metrics: Mapping[str, MetricConfig] = field(default_factory=dict)
    #: The audience library (``audiences/``), re-read with the metrics.
    _audiences: Mapping[str, Any] = field(default_factory=dict)
    #: Audience files that did not load, said where the library is listed.
    audience_problems: list[str] = field(default_factory=list)
    #: The warnings the most recent selection resolve produced.
    selection_warnings: list[str] = field(default_factory=list)

    # ── construction ────────────────────────────────────────────────────────

    @classmethod
    def for_dashboard(
        cls,
        *,
        project: ProjectConfig,
        project_root: Path,
        tables: InternalTablesManager,
        manager: BaseDatabaseManager | None,
        db_lock: threading.Lock,
        jobs: JobManager,
        profile: str | None,
        selectors: Sequence[str] = (),
        excludes: Sequence[str] = (),
        metrics: Mapping[str, MetricConfig] | None = None,
    ) -> ProjectHandle:
        """The handle ``abk dashboard`` serves: its pair, its lock, K=1."""
        handle = cls(
            project_root=project_root,
            project=project,
            profile_name=profile,
            pool=DbPool.single(tables, manager, db_lock),
            jobs=jobs,
            selectors=tuple(selectors),
            excludes=tuple(excludes),
            wording=DASHBOARD_WORDING,
        )
        if metrics is not None:
            handle._metrics = metrics
        return handle

    # ── identity ─────────────────────────────────────────────────────────────

    @property
    def name(self) -> str:
        return self.project.name

    # ── the selection ────────────────────────────────────────────────────────

    @property
    def metrics(self) -> Mapping[str, MetricConfig]:
        with self.selection_lock:
            return self._metrics

    @property
    def audiences(self) -> Mapping[str, Any]:
        with self.selection_lock:
            return self._audiences

    def load_audiences(self) -> None:
        """Re-read ``audiences/`` (lenient: a broken file is listed, never fatal)."""
        from abkit.config.audience_config import load_audiences

        audiences, problems = load_audiences(self.project_root, self.project.paths.audiences)
        with self.selection_lock:
            self._audiences = audiences
            self.audience_problems = problems

    def set_experiments(self, experiments: Sequence[ExperimentEntry]) -> None:
        """Install the served selection, rejecting a duplicated name.

        ``select_experiments`` already keys its result by name, so a duplicate
        can only arrive from a hand-built caller — and it would be invisible:
        the list would show two identical rows while every lookup answered from
        one of them forever.

        The index is built BEFORE either field is replaced, so a duplicate
        leaves the previously served selection intact rather than half of it.
        """
        by_name: dict[str, ExperimentEntry] = {}
        for path, experiment in experiments:
            if experiment.name in by_name:
                first = by_name[experiment.name][0]
                raise InvalidRequestError(
                    f"duplicate experiment name {experiment.name!r} in the "
                    f"{self.wording.duplicate_scope} ({first} and {path})"
                )
            by_name[experiment.name] = (path, experiment)
        with self.selection_lock:
            self._experiments = list(experiments)
            self._by_name = by_name

    def experiment_entry(self, name: str) -> ExperimentEntry | None:
        """The ``(path, config)`` for *name*, or ``None`` if it is not served."""
        with self.selection_lock:
            return self._by_name.get(name)

    def served_experiments(self) -> list[ExperimentEntry]:
        """The served selection, snapshotted under the lock."""
        with self.selection_lock:
            return list(self._experiments)

    def require_experiment(self, name: str) -> ExperimentEntry:
        """The served entry a request BODY names, or a 400.

        Unknown is a 400, not a 404: the resource is the route, which exists,
        and the fault is in the body. A name in a PATH is the caller's to map
        to a 404 (``queries`` does).
        """
        entry = self.experiment_entry(name)
        if entry is None:
            raise InvalidRequestError(
                f"unknown experiment: {name} is not in this {self.wording.scope}"
            )
        return entry

    def reload(self) -> list[str]:
        """Re-resolve the selection from disk; return the warnings, never raise.

        THE re-derivation seam (m11 UI-1). Every editor action calls it after a
        successful write, and a door's manual "reload" is its other caller.

        It never raises, and that is the whole design: the write has already
        landed by the time it runs, so a failure here — a sibling YAML that no
        longer parses, a name collision the editor could not have known about —
        must not turn a successful save into a 500 with no reply. The previous
        selection stays served and the reason rides back in the warnings.

        It re-resolves the handle's OWN selectors: re-deriving them would
        silently widen an edited page to the whole project.
        """
        from abkit.config import select_experiments
        from abkit.tuning.config_files import load_metric_configs

        kept = self.wording.kept_selection
        # The whole read-modify-write is one critical section, not three. Two
        # reloads in flight would otherwise interleave resolve-A → resolve-B →
        # install-B → install-A, and the STALE resolver wins — the page would
        # silently drop the change that finished second. `selection_lock` is an
        # RLock so the accessors below can re-enter it.
        with self.selection_lock:
            try:
                resolved, warnings = select_experiments(
                    self.project_root, self.selectors, self.excludes
                )
            except Exception as exc:  # noqa: BLE001 — a broken project must not kill a save
                return [
                    f"the project could not be re-read after the change "
                    f"({type(exc).__name__}: {exc}) — {kept}"
                ]
            try:
                self.set_experiments(resolved)
            except ValueError as exc:
                return [f"{exc} — {kept}"]
            self._metrics = load_metric_configs(self.project_root, self.project)
            self.load_audiences()
            self.selection_warnings = list(warnings)
            if self.on_selection_installed is not None:
                self.on_selection_installed()
            return list(warnings)

    # ── the database ─────────────────────────────────────────────────────────

    def require_pool(self) -> DbPool:
        """The connection pool, or :class:`NotReadyError` when there is none."""
        if self.pool is None:
            raise NotReadyError(
                f"project {self.name!r} was opened without profiles.yml, so it has no "
                "database to read — add the profile, or ask for something that needs none"
            )
        return self.pool

    def close(self) -> None:
        """Close the pool's connections (best effort)."""
        if self.pool is not None:
            self.pool.close()


def load_project(
    root: Path | str,
    *,
    selectors: Sequence[str] = (),
    excludes: Sequence[str] = (),
    profile: str | None = None,
    pool_size: int = 1,
    wording: DoorWording = GENERIC_WORDING,
    statement_timeout: float | None = None,
) -> ProjectHandle:
    """Open the project at *root* as a :class:`ProjectHandle` (m17 APP-1).

    The CLI's ``load_project_context`` does this for a command. Four of its
    rules are deliberately relaxed, because a server or an MCP process is not a
    command typed inside a project (m17 §0.3, review #2):

    1. **An explicit, ABSOLUTE root, never the cwd.** A process an MCP client
       launched, or a container entrypoint, has no meaningful cwd, so neither a
       search up from it nor a relative root resolved against it is accepted.
       A door that takes a relative path from its operator resolves it itself.
    2. **A ``ControlError``, never ``click``.** Every refusal here is an
       :class:`~abkit.control.errors.InvalidRequestError`, which each door maps
       to its own surface.
    3. **An empty project is a project.** ``validate_project_configs`` refuses a
       missing or empty ``experiments/``/``metrics/`` directory. A server must
       still list a project nobody has populated yet, with zero experiments.
       Likewise a project with a broken experiment YAML still opens: its
       selection is empty and ``selection_warnings`` names the fault, so one
       bad file cannot take a project off a multi-project server at startup.
       ``reload()`` installs the real selection once the file is fixed.
    4. **``profiles.yml`` is optional.** Without it the handle has no pool, and
       only database questions fail (:meth:`ProjectHandle.require_pool`).
       Listing configs and planning a draft need none.

    The project file and ``profiles.yml`` are NOT relaxed: a project whose
    identity or connection cannot be read is refused.

    No connection is opened here (see the module docstring for what the first
    checkout does). The selection is resolved through ``select_experiments``,
    the CLI's own resolver, so ``--select`` means the same thing to every door;
    an unmatched selector is a warning there, and it is one here.
    """
    from abkit.config import ProfilesConfig, ProjectConfig, select_experiments
    from abkit.tuning.config_files import load_metric_configs
    from abkit.tuning.jobs import JobManager

    raw_root = Path(root)
    if not raw_root.is_absolute():
        raise InvalidRequestError(
            f"the project root must be an absolute path, got {str(root)!r} — "
            "resolve it before opening the project"
        )
    project_root = raw_root.resolve()
    project_file = project_root / "abkit_project.yml"
    if not project_file.is_file():
        raise InvalidRequestError(f"not an abkit project: no abkit_project.yml in {project_root}")
    try:
        project = ProjectConfig.from_yaml_file(project_file)
    except Exception as exc:
        raise InvalidRequestError(f"abkit_project.yml: {exc}") from exc

    profiles: ProfilesConfig | None = None
    pool: DbPool | None = None
    profiles_path = project_root / "profiles.yml"
    if profiles_path.exists():
        try:
            profiles = ProfilesConfig.from_yaml(profiles_path)
            profiles.get_profile(profile)
        except Exception as exc:
            raise InvalidRequestError(f"profiles.yml: {exc}") from exc
        pool = DbPool.lazy(
            _slot_factory(profiles, profile, project.name, statement_timeout),
            pool_size,
            evict_after=None if statement_timeout is None else 2 * statement_timeout,
        )
    elif profile is not None:
        raise InvalidRequestError(
            f"--profile {profile!r} was given, but {project_root} has no profiles.yml"
        )

    resolved: list[ExperimentEntry] = []
    try:
        resolved, warnings = select_experiments(project_root, tuple(selectors), tuple(excludes))
    except Exception as exc:  # noqa: BLE001 — one broken file must not take the project away
        warnings = [
            f"the experiments could not be read ({type(exc).__name__}: {exc}) — nothing is "
            "served until the config is fixed and the project reloaded"
        ]

    handle = ProjectHandle(
        project_root=project_root,
        project=project,
        profile_name=profile,
        pool=pool,
        jobs=JobManager(),
        selectors=tuple(selectors),
        excludes=tuple(excludes),
        profiles=profiles,
        wording=wording,
    )
    handle.set_experiments(resolved)
    handle._metrics = load_metric_configs(project_root, project)
    handle.load_audiences()
    handle.selection_warnings = list(warnings)
    return handle


#: Projects already warned about an unbounded backend — once per process, not
#: once per connection (a pool reopens connections after every eviction).
_UNBOUNDED_WARNED: set[str] = set()


def _slot_factory(
    profiles: ProfilesConfig,
    profile: str | None,
    project_name: str,
    statement_timeout: float | None = None,
) -> Callable[[], DbSlot]:
    def factory() -> DbSlot:
        from abkit.database.internal_tables import InternalTablesManager

        try:
            # Read-only open: a door never issues DDL (no CREATE DATABASE/SCHEMA
            # IF NOT EXISTS), and on a read-only user that statement would fail
            # on privileges before IF NOT EXISTS is even consulted.
            manager = profiles.create_manager(profile, ensure_locations=False)
        except Exception as exc:
            # A driver's connection error quotes host, port, user — sometimes
            # more. The caller gets the type; the operator's stderr the rest.
            print(
                f"abkit: project {project_name!r}: could not open the database: "
                f"{type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            raise NotReadyError(
                f"project {project_name!r}: could not open the database "
                f"({type(exc).__name__}) — the server log has the details"
            ) from exc
        if statement_timeout is not None:
            try:
                bounded = manager.set_statement_timeout(statement_timeout)
            except Exception as exc:  # noqa: BLE001 — MariaDB / old MySQL reject the variable
                bounded = False
                reason = f" ({type(exc).__name__})"
            else:
                reason = ""
            if not bounded and project_name not in _UNBOUNDED_WARNED:
                _UNBOUNDED_WARNED.add(project_name)
                print(
                    f"abkit: project {project_name!r}: no server-side statement timeout on "
                    f"this backend{reason}; a timed-out call's query runs until the database "
                    "finishes it",
                    file=sys.stderr,
                )
        return DbSlot(tables=InternalTablesManager(manager), manager=manager)

    return factory

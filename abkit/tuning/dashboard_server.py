"""The dashboard localhost server (``docs/specs/m11-implementation-plan.md``
DASH-3 + DASH-4).

The project-level cockpit's transport: a pure-stdlib ``ThreadingHTTPServer``
bound to ``127.0.0.1`` with a one-shot token, serving the metadata-only boot
page and, per row, one lazily-fetched statistics reply built by
``tuning/overview.py`` (DASH-2). Every job route — Run / Explore / Unlock /
Clean (DASH-4) — sits on top of the :class:`~abkit.tuning.jobs.JobManager` this
server holds (DASH-1).

**The dashboard computes no statistic and takes no pipeline lock** (§0.5(d) as
restated by UI-1). That is the whole of the launcher invariant, and it is what
the two gates in ``tests/tuning/test_dashboard_server.py`` have always actually
enforced — an AST scan proving this module never names the lock API, plus a spy
proving no route reaches it through a helper. Every verdict comes from
``readout.evaluate()`` — through ``overview.py`` for a row, through
``reporting.build_report_payload`` for the Open button's report page — and every
*pipeline* action is a real ``abk`` subprocess spawned by DASH-4's routes,
exactly as if typed at a terminal. The two reads that do touch the warehouse are
the row fill and (in the no-copy default) that report page's cohort snapshot;
both go through the single ``InternalTablesManager``/manager pair serialized by
``db_lock`` — a DB-API connection is not thread-safe.

**The editor (UI-1) writes YAML, and that is not a violation of the above.**
M11 wrote the invariant as "computes a statistic, turns a knob, writes a config
or takes the pipeline lock", which folded a fourth clause into it that no gate
ever checked; what the invariant protects is that no number on the page was
produced here and that nothing here can block a pipeline. A config write does
neither. ``POST /api/experiment/{save,create,delete}`` go through
``tuning/config_files.py`` — validate (both levels) → archive verbatim →
atomic write — and the file they touch is the operator's own declaration, not
a result. What a write DOES do is make the boot snapshot stale, which is why
this module now owns a re-resolution seam (``reload_selection``) instead of the
"restart the dashboard" note M11 left behind.

Two deltas from ``abkit/tuning/server.py`` — that is, from **the dtk-tune
pattern** ``abkit/tuning/server.py`` mirrors, **not** from dtk-ui, which
already behaves the way this module does (``detektkit/detectkit/ui/server.py``
gates GET too and never self-shuts-down; §0.5(b) records that REPORT's "2
deltas from dtk" phrasing was measured against the wrong donor file):

1. **The token gates EVERY request, GET included.** ``tuning/server.py`` serves
   its one baked page to any unauthenticated GET and gates only the POSTs —
   defensible for a single-experiment page whose whole content is already
   public to whoever can reach the port, but wrong here: ``GET
   /api/stats/<experiment>`` reads the warehouse, and ``GET /`` enumerates
   every experiment in the project. Authorization happens BEFORE routing, so a
   403 also cannot be used to probe which paths exist.
2. **The server never shuts itself down.** ``tuning/server.py``'s ``/apply`` is
   terminal and spawns ``threading.Thread(target=srv.shutdown, …)``; the
   dashboard has no terminal action at all — it serves until Ctrl-C. No code
   path in this module may call ``server.shutdown()``, which
   ``tests/tuning/test_dashboard_server.py`` pins with an AST gate over this
   file (the copy-paste that would reintroduce it is exactly what §0.5(b)
   warns about). ``server.jobs.shutdown()`` in :func:`serve_dashboard`'s
   ``finally`` is the *job registry*'s teardown, not the HTTP server's.

Read routes (DASH-3): ``GET /`` (the baked page), ``GET
/api/stats/<experiment>``, ``GET /api/jobs``, ``GET /api/job/<id>?offset=``,
plus ``GET /api/experiment-source/<name>`` (DASH-4 — the experiment's raw YAML,
carrying since UI-1 the digest the editor saves against), ``GET
/api/experiments`` (the served selection, in the boot payload's own shape) and
``GET /experiment/<name>`` (DASH-5 — the full report page behind the Open
button, the one route that answers HTML rather than JSON). Job routes (DASH-4):
``POST /api/run`` (optionally one ``metric``), ``POST /api/unlock``, ``POST
/api/clean``, ``POST /api/explore`` and ``POST /api/job/<id>/stop``. Every one
of them spawns — or stops — a real ``abk`` subprocess; none of them computes,
reads the warehouse, or writes a file. Run / Unlock / Clean answer as soon as the
child exists (a selector resolve, then ``Popen``), but **``/api/explore`` is a
long request by design**: it holds the response until the spawned cockpit prints
its URL, up to ``explore_url_timeout`` (90 s), so a client must give that one
route a long fetch timeout and a spinner.

Editor routes (UI-1): ``POST /api/experiment/save``, ``POST
/api/experiment/create``, ``POST /api/experiment/delete``, plus ``POST
/api/reload``. They mutate YAML through ``tuning/config_files.py`` and then
re-resolve the selection; none of them spawns a process, reads the warehouse or
takes the pipeline lock. Two refusals they own that a job route does not: a
stale ``digest`` (the file changed on disk since the editor opened it — an
``abk explore`` Apply, or a second tab), and a live job on the same experiment
(a running ``abk run`` has already read the config it is running, and a live
cockpit's Apply would overwrite whatever is saved here).

The one thing a job route deliberately does NOT do: take the pipeline lock, not
even briefly. The one process that does is the spawned child, in its own OS
process, exactly as if the command had been typed.

There is deliberately **no caching layer**: every ``/api/stats`` call re-reads
the DB, matching the donor. DASH-5's fixed-concurrency-3 client pool is what
bounds the load, not a server-side cache — and since ``db_lock`` serializes
those reads, a project of very long experiments loads its list in about the
sum of its reads, not the slowest one. Acceptable per the donor's own
one-connection-per-manager precedent (§DASH-3 "Risks / hotspots"): a comment,
not a fix, in this WP.

The served **selection** and the baked page were, in M11, snapshots taken at
boot and never refreshed — a restart was the only way to pick up an edited
YAML. UI-1 makes the editor the surface that edits them, so both are now
re-derived by :meth:`_DashboardServer.reload_selection`: every mutation route
calls it, ``POST /api/reload`` is the manual form, and the pair
(``experiments``, its by-name index, ``metrics``, ``html``) is written and read
under ``selection_lock``, never touched directly — the explore session's
cache-lock discipline. Two consequences worth knowing: a **failed** reload
(a broken sibling YAML, a name collision) keeps the previous selection and says
so in the reply rather than 500-ing after a write that already landed, and a
newly created experiment outside this cockpit's ``--select`` is reported as
created-but-not-shown instead of silently missing. The YAML *text* the source
route returns is still read live off disk, so between two reloads it can
legitimately disagree with the parsed config every other route uses.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import sys
import threading
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import parse_qs, unquote, urlparse

from abkit import __version__
from abkit.control import Actor, ControlError, ProjectHandle, actions, commands, queries, serialize
from abkit.control.proposals import MAX_SOURCE_BYTES

# `config_files` is the editor's write seam. The dashboard no longer calls it
# itself (`control.actions` does), but it stays reachable as this module's
# attribute: it is the one name a failure-injection test patches to make a
# write fail, and the module object is shared, so the patch reaches the layer.
from abkit.tuning import config_files  # noqa: F401
from abkit.tuning.html import render_dashboard_html
from abkit.tuning.jobs import JobManager, JobManagerClosed
from abkit.tuning.overview import (
    ALL_WINDOW_PRESETS,
    WINDOW_PRESETS,
    UnknownWindowPreset,
    build_overview_boot_entries,
    validate_window_preset,
)
from abkit.tuning.payload import _ms
from abkit.tuning.server import _quiet_stderr
from abkit.utils.datetime_utils import now_utc_naive

if TYPE_CHECKING:
    from abkit.config.experiment_config import ExperimentConfig
    from abkit.config.metric_config import MetricConfig
    from abkit.config.project_config import ProjectConfig
    from abkit.database.internal_tables import InternalTablesManager
    from abkit.database.manager import BaseDatabaseManager

#: The window preset a dashboard boots with (``abk dashboard --window``'s
#: default, DASH-6 — exported so the CLI never spells a second copy).
DEFAULT_WINDOW_PRESET = "30d"

_MAX_BODY = 5_000_000  # generous cap on a posted job request (DASH-4)
_MAX_DRAIN = 32_000_000  # how much of an oversized body to drain before the 413

_STATS_PREFIX = "/api/stats/"
_JOB_PREFIX = "/api/job/"
_SOURCE_PREFIX = "/api/experiment-source/"
_REPORT_PREFIX = "/experiment/"
_STOP_SUFFIX = "/stop"

#: UI-1's editor verbs. Under ``/api/experiment/`` (singular) rather than the
#: report page's ``/experiment/`` prefix or the source route's, so no GET route
#: can ever read one of these as an experiment NAME.
_SAVE_PATH = "/api/experiment/save"
_CREATE_PATH = "/api/experiment/create"
_DELETE_PATH = "/api/experiment/delete"
_RELOAD_PATH = "/api/reload"

#: Cap on a posted string field (an experiment or metric name). Both are looked
#: up rather than parsed, so the cap is not about parsing: an unbounded value
#: would be echoed back inside the "unknown …" 400, turning a 5 MB body into a
#: 5 MB error.
_MAX_FIELD = 200

#: Cap on the YAML text ``GET /api/experiment-source`` returns — and, since
#: UI-1, on the text a save may POST back. A config is a few kB; the bound is
#: what keeps a pathological file out of a JSON reply (``truncated`` says so on
#: the wire, the house discipline of ``_MAX_LINES`` / ``MAX_STAT_POINTS``). It
#: is the SAME constant on both sides on purpose: a file the editor could only
#: read truncated must not be savable, or the save would write back the prefix
#: it was shown and silently drop the rest.
_MAX_SOURCE_BYTES = MAX_SOURCE_BYTES  # shared with the hosted door's proposals (m17 APP-6)

#: How long ``POST /api/explore`` waits for the spawned cockpit to print its
#: URL. The donor's 90 s, and its risk too: a legitimately slow session load
#: (large project, cold DB) surfaces as "did not start in time" with the child's
#: own output attached. Per-server so a test can shrink it; a CLI override is a
#: named follow-up, not this WP.
_EXPLORE_URL_TIMEOUT = 90.0

#: How long a caller that did NOT spawn the cockpit waits for its URL. Every
#: waiter holds a request thread, and repeat clicks all land on the one deduped
#: job — so only the caller that started it pays the full timeout, and the rest
#: are told "still starting" in seconds instead of piling up 90 s deep. (A
#: bounded admission semaphore, the shape ``tuning/server.py`` uses for its own
#: long route since m10 WP4, is the follow-up if that ever proves too generous.)
_EXPLORE_DEDUP_WAIT = 10.0


def window_preset_order() -> list[str]:
    """The presets shortest-first, with ``"all"`` last — the selector's order.

    Derived from :data:`~abkit.tuning.overview.WINDOW_PRESETS`' day counts
    rather than written out, so adding a preset there reaches the page without
    a second edit here.
    """
    fixed = sorted(WINDOW_PRESETS, key=lambda preset: WINDOW_PRESETS[preset])
    return [*fixed, *sorted(ALL_WINDOW_PRESETS - set(fixed))]


# ── the spawned CLI (DASH-4; moved to control/commands.py by m17 APP-1) ───────
#
# Every mutation the cockpit offers is one of these argv lists in a subprocess.
# The builders, the bootstrap and the selector rules now live in
# `abkit/control/commands.py`, so `abk serve` spawns the same command. The
# names below are the dashboard's view of them. They stay module-level, and
# the wrappers read `_CLI_PREFIX` at CALL time, so a test can point every
# route at a stub `abk` by patching one attribute here.

_CLI_BOOTSTRAP = commands.CLI_BOOTSTRAP
_CLI_PREFIX: tuple[str, ...] = commands.CLI_PREFIX
_EXPLORE_URL_RE = commands.EXPLORE_URL_RE
_subprocess_env = commands.subprocess_env
_escape_glob = commands.escape_glob
_selector_for = commands.selector_for
_explore_url = commands.explore_url

#: The dashboard's actor: the local operator, through the web door.
_LOCAL_WEB = Actor.local("web")


def _run_argv(*, select: str, metric: str | None, profile: str | None) -> list[str]:
    """``abk run --select … [--metric …] [--profile …]`` (DASH-4a's flag)."""
    return commands.run_argv(select=select, metric=metric, profile=profile, prefix=_CLI_PREFIX)


def _unlock_argv(*, select: str, profile: str | None) -> list[str]:
    """``abk unlock --select … [--profile …]``."""
    return commands.unlock_argv(select=select, profile=profile, prefix=_CLI_PREFIX)


def _clean_argv(*, select: str, profile: str | None) -> list[str]:
    """``abk clean --select … --execute [--profile …]`` (see ``commands.clean_argv``)."""
    return commands.clean_argv(select=select, profile=profile, prefix=_CLI_PREFIX)


def _explore_argv(*, select: str, profile: str | None) -> list[str]:
    """``abk explore --select … --no-open [--profile …]``."""
    return commands.explore_argv(select=select, profile=profile, prefix=_CLI_PREFIX)


def _label_for(argv: Sequence[str]) -> str:
    """The job label: the command an operator would have typed."""
    return commands.label_for(argv, _CLI_PREFIX)


def _verified_selector(srv: _DashboardServer, entry: tuple[Path, ExperimentConfig]) -> str:
    """The ``--select`` value for *entry*, proven to still name that experiment."""
    return commands.verified_selector(
        srv.project_root, entry, stale_hint=srv.handle.wording.stale_selection
    )


# ── posted-body validation (every failure is a ValueError → 400) ─────────────


def _load_json(body: bytes) -> dict[str, Any]:
    """The posted JSON object.

    Raises ``ValueError`` for anything else — including a bodyless POST, which
    read as ``{}`` would land on ``'select' is required`` and send the client
    looking for a field it did send (in a body that never arrived, or arrived
    empty because a fetch dropped its payload). Same status either way; the
    guard exists so the message names the actual fault. ``UnicodeDecodeError``
    and ``JSONDecodeError`` are both ``ValueError`` subclasses, so ``do_POST``'s
    handler answers 400 for all three.
    """
    if not body.strip():
        raise ValueError("a JSON body is required")
    try:
        payload = json.loads(body.decode("utf-8"))
    except RecursionError as exc:
        # 30 kB of `[[[[…` exhausts the decoder's stack, and RecursionError is a
        # RuntimeError — so without this it lands in do_POST's generic handler
        # and a malformed BODY is reported as a 500 naming an internal class.
        raise ValueError("the JSON body is nested too deeply") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"the body must be a JSON object, got {type(payload).__name__}")
    return payload


def _reject_unknown_fields(payload: dict[str, Any], allowed: set[str]) -> None:
    """Refuse a body carrying a field this route does not act on.

    Ignoring it (the donor's shape) is the silent half of a feature that does not
    exist: a client posting ``{"full_refresh": true}`` to ``/api/run`` would get
    a plain run and no hint that the flag went nowhere. Adding a knob stays a
    deliberate act on both sides.

    A ``null`` value is exempt, because it asks for nothing: ``metric`` is
    allowed on ``/api/run`` only, and a client whose request helper always emits
    ``{select, metric}`` spells "the whole experiment" as ``metric: null`` —
    exactly the convention :func:`_string_field` blesses. Refusing that on the
    other three routes would fail Unlock/Clean/Explore for a client that followed
    the documented rule; a non-null unknown field is still refused.
    """
    named = {key for key, value in payload.items() if value is not None}
    unknown = sorted(str(key)[:_MAX_FIELD] for key in named - allowed)
    if unknown:
        raise ValueError(
            f"unknown field(s) {', '.join(repr(key) for key in unknown[:5])} — "
            f"this route accepts {', '.join(sorted(allowed))}"
        )


def _string_field(payload: dict[str, Any], field: str, *, required: bool = True) -> str | None:
    """A posted string field, validated; ``None`` only for an absent optional one.

    A JSON ``null`` reads as absent (clients spell "no metric" that way), but an
    EMPTY string does not: a blank is a client bug, and answering it with the
    whole-experiment run it does not mean is the ``keep_blank_values`` lesson
    from the GET side.
    """
    value = payload.get(field)
    if value is None:
        if required:
            raise ValueError(f"'{field}' is required")
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{field}' must be a non-empty string")
    if len(value) > _MAX_FIELD:
        raise ValueError(f"'{field}' is longer than {_MAX_FIELD} characters")
    return value


def _text_field(payload: dict[str, Any], field: str) -> str:
    """A posted YAML document, validated as transport (never as a config).

    Separate from :func:`_string_field` because the cap is four orders of
    magnitude apart: a name is looked up (200 chars), a document is written
    (:data:`_MAX_SOURCE_BYTES`, the same bound the read route truncates at, so
    a file the editor could only show truncated cannot be saved back).
    Emptiness is refused here rather than by the YAML parser, whose message for
    ``""`` would be about a mapping.
    """
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{field}' must be a non-empty YAML document")
    if len(value.encode("utf-8")) > _MAX_SOURCE_BYTES:
        raise ValueError(
            f"'{field}' is larger than {_MAX_SOURCE_BYTES} bytes — edit a file that "
            "size in your editor, not here"
        )
    return value


def _flag_field(payload: dict[str, Any], field: str) -> bool:
    """A posted boolean, as a boolean and nothing else.

    ``force`` overrides a refusal, so a truthy STRING must not silently arm it:
    a client sending ``"false"`` would get exactly the behaviour it asked not
    to have. Absent (or ``null``) is ``False``; anything but a real JSON boolean
    is a 400.
    """
    value = payload.get(field)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ValueError(f"'{field}' must be true or false, got {type(value).__name__}")
    return value


def _target_name(srv: _DashboardServer, payload: dict[str, Any]) -> str:
    """The served experiment a route's ``select`` names, checked FIRST.

    The served index is the authority — a route can only act on an experiment
    the page is showing. Unknown is a 400 (``ProjectHandle.require_experiment``),
    not the 404 an unknown ``GET /api/stats/<name>`` gets: the resource here is
    the route, which exists, and the fault is in the body. Resolved before the
    route's other fields are parsed, so a request with several faults names the
    same one it always did.
    """
    name = _string_field(payload, "select")
    assert name is not None  # required=True never returns None
    srv.handle.require_experiment(name)
    return name


class _DashboardServer(ThreadingHTTPServer):
    """Localhost server holding the per-serve state the handler reads.

    Since m17 APP-1 the project state is a
    :class:`~abkit.control.project.ProjectHandle` (:attr:`handle`): the served
    selection and its lock, the metric configs, the K=1 connection pool and the
    job registry. What stays here is the transport's own: the token, the baked
    page, the boot window, the echo, the explore wait. The properties below are
    the handle's fields under the names every route and test has always used.
    """

    #: Declared, deliberately NOT defaulted: every route needs it, and
    #: ``build_dashboard_server`` sets it before the socket is ever served. A
    #: stand-in ``None`` would turn "constructed wrongly" into a ``NoneType``
    #: error deep inside a row build; an unset attribute says so at the first
    #: access instead.
    handle: ProjectHandle

    # Don't block interpreter exit on in-flight request threads.
    daemon_threads = True
    # The dashboard's boot render fires one /api/stats request per row, so a
    # project-sized burst of simultaneous connections is the NORMAL case, not
    # an edge — socketserver's default backlog of 5 is not (the explore server
    # raised it for a knob-drag burst; m10 WP4).
    request_queue_size = 64

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler]) -> None:
        super().__init__(address, handler)
        self.token: str = ""
        self.html: str = ""
        self.initial_window: str = DEFAULT_WINDOW_PRESET
        self.echo: Callable[[str], None] = print
        # How long POST /api/explore waits for the spawned cockpit's URL line.
        self.explore_url_timeout: float = _EXPLORE_URL_TIMEOUT
        # The one InternalTablesManager holds a single connection — serialize
        # every route that touches it. It is the lock of the handle's ONE pool
        # slot (m17 D12, K=1), so holding it here blocks every pooled read.
        # Never held while a subprocess runs: spawning is fire-and-forget and
        # polling its output touches no DB.
        self.db_lock = threading.Lock()

    # -- the handle's fields, under their dashboard names ---------------------

    @property
    def project(self) -> ProjectConfig:
        return self.handle.project

    @property
    def project_root(self) -> Path:
        return self.handle.project_root

    @property
    def profile(self) -> str | None:
        return self.handle.profile_name

    @property
    def jobs(self) -> JobManager:
        """Every spawned `abk` subprocess (DASH-4's routes; DASH-1's registry)."""
        return self.handle.jobs

    @property
    def selectors(self) -> tuple[str, ...]:
        """The ``--select`` this cockpit was started with (empty = the whole project)."""
        return self.handle.selectors

    @selectors.setter
    def selectors(self, value: Sequence[str]) -> None:
        self.handle.selectors = tuple(value)

    @property
    def excludes(self) -> tuple[str, ...]:
        return self.handle.excludes

    @excludes.setter
    def excludes(self, value: Sequence[str]) -> None:
        self.handle.excludes = tuple(value)

    @property
    def selection_lock(self) -> threading.RLock:
        """Guards the selection, its index, the metrics and the baked ``html``.

        A reader taking three of them across a reload would render a row whose
        config it cannot look up (the explore session's cache_lock discipline,
        m10 WP4).
        """
        return self.handle.selection_lock

    @property
    def editor_lock(self) -> threading.Lock:
        """Serializes the EDITOR's writes end to end (``actions._edit``)."""
        return self.handle.editor_lock

    def set_experiments(self, experiments: Sequence[tuple[Path, ExperimentConfig]]) -> None:
        """Install the served selection, rejecting a duplicated name."""
        self.handle.set_experiments(experiments)

    def experiment_entry(self, name: str) -> tuple[Path, ExperimentConfig] | None:
        """The ``(path, config)`` for *name*, or ``None`` if it is not served."""
        return self.handle.experiment_entry(name)

    def served_experiments(self) -> list[tuple[Path, ExperimentConfig]]:
        """The served selection, snapshotted under the lock."""
        return self.handle.served_experiments()

    def served_html(self) -> str:
        """The baked page, snapshotted under the lock (a reload re-bakes it)."""
        with self.selection_lock:
            return self.html

    def rebake(self) -> None:
        """Re-render the boot page from the current selection.

        Cheap and worth doing on every reload: without it a browser refresh
        after a create would paint the pre-create list, and the client's own
        refresh would then have to correct a page the operator already read.
        Installed as the handle's ``on_selection_installed``, so it runs INSIDE
        the reload's critical section and the page cannot lag the index.
        """
        with self.selection_lock:
            self.html = render_dashboard_html(
                _boot_payload(
                    project=self.project,
                    project_root=self.project_root,
                    experiments=self.served_experiments(),
                    initial_window=self.initial_window,
                    profile=self.profile,
                )
            )

    def reload_selection(self) -> list[str]:
        """Re-resolve the selection from disk; return the warnings, never raise.

        THE re-derivation seam (UI-1), now ``ProjectHandle.reload``: a failure
        keeps the previous selection and rides back in the warnings, because the
        write that prompted the reload has already landed.
        """
        return self.handle.reload()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Keep the terminal clean: a client dropping its socket is routine.

        The stdlib default dumps a full traceback per handler-thread exception —
        on Ctrl-C, or a browser abandoning the boot burst, that is a wall of
        BrokenPipe noise. Client disconnects are swallowed; anything else is
        echoed as one compact line, so a real bug is still visible.

        The echo itself is suppressed, and that is not defensiveness for its own
        sake: ``socketserver`` calls this from inside its own ``except``, so an
        exception raised HERE propagates out of ``_handle_request_noblock`` and
        kills ``serve_forever``. ``abk dashboard | head`` closing stdout would
        otherwise take the whole cockpit down through its logger (the donor
        leaves this unguarded).
        """
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        with contextlib.suppress(Exception):
            self.echo(f"  [dashboard] request error: {type(exc).__name__}: {exc}")


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:  # silence default stderr logging
        return

    def _srv(self) -> _DashboardServer:
        return cast(_DashboardServer, self.server)

    def _authorized(self, srv: _DashboardServer) -> bool:
        """The token check EVERY request passes through — delta 1 (docstring).

        Compared as BYTES: ``compare_digest`` refuses ``str`` arguments
        carrying non-ASCII characters, so ``?token=α`` would raise here —
        before ``do_GET``'s handler wrapping — and answer nothing at all.
        """
        query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
        return secrets.compare_digest(
            query.get("token", [""])[0].encode("utf-8"), srv.token.encode("utf-8")
        )

    def do_GET(self) -> None:
        """Every GET: authorize, route, and answer even on a defect.

        Only ``UnknownWindowPreset`` maps to 400 — every other query argument a
        GET route takes is already validated by the route itself (the experiment
        name by a lookup, ``offset`` by a regex), so a stray ``ValueError`` here
        means a server defect and gets a 500 rather than being dressed up as a
        bad request. That is DASH-2's stated reason for naming the exception:
        "so DASH-3 can answer 400 for it and 500 for anything else instead of
        guessing which ``ValueError`` it caught."
        """
        srv = self._srv()
        if not self._authorized(srv):
            self._reply_error(403, "bad token")
            return
        try:
            self._route_get(srv)
        except UnknownWindowPreset as exc:
            self._reply_error(400, f"{exc}")
        except ControlError as exc:
            # The layer's expected failures carry their own status: an unknown
            # name in the PATH is a 404, a malformed `offset` a 400 (m17 APP-1).
            self._reply_error(exc.http_status, f"{exc}")
        except Exception as exc:  # noqa: BLE001 — never kill the serving thread
            self._reply_error(500, f"{type(exc).__name__}: {exc}")

    def do_POST(self) -> None:
        """Authorization + transport for the job routes.

        The token check comes first here too, so a new route inherits it by
        extending ``_route_post`` rather than by remembering to gate.

        Here ``ValueError`` DOES map to 400, unlike ``do_GET``: a POST body is
        arbitrary client-supplied JSON, ``json.JSONDecodeError`` *is* a
        ``ValueError``, and "malformed request" is what the explore server
        answers 400 for. The asymmetry is the difference between an argument the
        route parses and one it looks up — and it is why every body validator in
        this module signals by raising ``ValueError``.

        ``JobManagerClosed`` is the one status the routes cannot express as a
        reply: it means the cockpit is tearing down (Ctrl-C), so the spawn was
        refused and its child already killed. 503, not the busy 400 — "try
        later" would be a lie about a server that is going away.
        """
        srv = self._srv()
        if not self._authorized(srv):
            self._reply_error(403, "bad token")
            return
        body = self._read_body()
        if body is None:
            return  # already replied 400/413
        try:
            self._route_post(srv, body)
        except JobManagerClosed as exc:
            self._reply_error(503, f"{exc}")
        except ControlError as exc:
            # Before ValueError: most of the layer's errors ARE ValueErrors (a
            # 400 either way), but an unknown job in a stop PATH is a 404.
            self._reply_error(exc.http_status, f"{exc}")
        except ValueError as exc:
            self._reply_error(400, f"{exc}")
        except OSError as exc:
            # A spawn that could not even start: the project root moved out from
            # under the running cockpit, or the OS refused a fork. Server-side,
            # so 500 — but say WHERE it tried to run, because a bare errno on a
            # POST reads like a routing bug.
            self._reply_error(
                500,
                f"could not start a subprocess in {srv.project_root}: "
                f"{type(exc).__name__}: {exc}",
            )
        except Exception as exc:  # noqa: BLE001 — never kill the serving thread
            self._reply_error(500, f"{type(exc).__name__}: {exc}")

    # -- transport helpers (the explore server's, minus the payload parsing) ---

    def _read_body(self) -> bytes | None:
        """The posted body, or ``None`` after replying 400/413.

        An oversized body is drained (bounded) before the 413 so the client
        reads the status instead of a broken pipe mid-upload — the explore
        server's discipline. An empty body is legal here: DASH-4's routes carry
        their arguments in JSON, but a bodyless POST must still reach routing
        and get the honest 404/400 for its path.
        """
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self._reply_error(400, "bad Content-Length header")
            return None
        if length < 0:
            # Not "too large": a negative length is a malformed header, and
            # calling it 413 would send the client looking for a body it shrank.
            self._reply_error(400, "bad Content-Length header")
            return None
        if length > _MAX_BODY:
            if length <= _MAX_DRAIN:
                with contextlib.suppress(OSError):
                    self.rfile.read(length)
            self._reply_error(413, "request body too large")
            return None
        return self.rfile.read(length) if length else b""

    def _reply_html(self, html: str) -> None:
        body = html.encode("utf-8")
        # A browser that navigated away mid-load closes the socket: suppress
        # the BrokenPipe rather than logging a traceback per dropped page load.
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            # `no-store` for the same reason the JSON replies carry it, and it
            # matters on both HTML routes: a report reopened after a Run must not
            # be the pre-run render, and the shell reloaded after a restart must
            # not be the previous selection's.
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def _reply_json(self, payload: dict[str, Any], code: int = 200) -> None:
        resp = json.dumps(payload, default=_json_default).encode("utf-8")
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            # Unlike the explore cockpit, whose answers are all POST replies,
            # every dynamic answer here is a GET at a URL that never changes
            # between polls — and a response with no validators is heuristically
            # cacheable. A cached row would show a verdict from before the run
            # the operator just launched.
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    def _reply_error(self, code: int, detail: str) -> None:
        """Error detail in the UTF-8 body, never the latin-1 status line.

        ``send_error`` writes the message into the status line, which is
        latin-1 only — a config/stats exception carrying an ``α`` or a unicode
        dash would then crash the response with ``UnicodeEncodeError`` instead
        of returning a clean error (the explore server's WP6 lesson).
        """
        body = detail.encode("utf-8")
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    # -- routing ---------------------------------------------------------------

    def _route_get(self, srv: _DashboardServer) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        # keep_blank_values: `?window=` / `?offset=` are client BUGS, and
        # parse_qs' default would drop them, making a blank indistinguishable
        # from an absent parameter — i.e. silently falling back to the boot
        # window or to offset 0. A blank value is a value, and gets a 400.
        query = parse_qs(parsed.query, keep_blank_values=True)
        if path == "/":
            self._reply_html(srv.served_html())
            return
        if path == "/api/experiments":
            self._reply_json(queries.selection(srv.handle))
            return
        if path.startswith(_STATS_PREFIX):
            window = query.get("window", [srv.initial_window])[0]
            self._handle_stats(srv, unquote(path[len(_STATS_PREFIX) :]), window)
            return
        if path == "/api/jobs":
            self._reply_json(queries.list_jobs(srv.handle))
            return
        if path.startswith(_SOURCE_PREFIX):
            self._handle_experiment_source(srv, unquote(path[len(_SOURCE_PREFIX) :]))
            return
        if path.startswith(_REPORT_PREFIX):
            self._handle_report(srv, unquote(path[len(_REPORT_PREFIX) :]).strip("/"))
            return
        if path.startswith(_JOB_PREFIX):
            job_id = unquote(path[len(_JOB_PREFIX) :]).strip("/")
            self._handle_job(srv, job_id, query.get("offset", ["0"])[0])
            return
        self._reply_error(404, f"not found: {path}")

    def _route_post(self, srv: _DashboardServer, body: bytes) -> None:
        """The job routes (DASH-4): spawn an ``abk`` subprocess, or stop one.

        Unrouted paths keep DASH-3's honest 404 — including ``/api/job/<id>``
        without the ``/stop`` suffix, which is a GET route.
        """
        path = urlparse(self.path).path
        if path == "/api/run":
            self._handle_run(srv, body)
            return
        if path == "/api/unlock":
            self._handle_pipeline_job(srv, body, actions.spawn_unlock)
            return
        if path == "/api/clean":
            self._handle_pipeline_job(srv, body, actions.spawn_clean)
            return
        if path == "/api/explore":
            self._handle_explore(srv, body)
            return
        if path == _SAVE_PATH:
            self._handle_save(srv, body)
            return
        if path == _CREATE_PATH:
            self._handle_create(srv, body)
            return
        if path == _DELETE_PATH:
            self._handle_delete(srv, body)
            return
        if path == _RELOAD_PATH:
            self._handle_reload(srv, body)
            return
        if path.startswith(_JOB_PREFIX) and path.endswith(_STOP_SUFFIX):
            job_id = unquote(path[len(_JOB_PREFIX) : -len(_STOP_SUFFIX)]).strip("/")
            self._handle_stop(srv, job_id)
            return
        self._reply_error(404, f"not found: {path}")

    # -- GET handlers: each one query (m17 APP-1) ------------------------------

    def _handle_stats(self, srv: _DashboardServer, name: str, window: str) -> None:
        """One experiment's row — the page fills the list in incrementally.

        Small per-experiment requests keep every exchange short (no browser
        abort on a project whose combined statistics take minutes) and let a
        failing experiment degrade to its own ``error`` field instead of
        sinking the list. ``queries.experiment_row`` validates the window
        BEFORE it checks a connection out: a request-level mistake must not
        queue behind a slow read.
        """
        self._reply_json(queries.experiment_row(srv.handle, name, window))

    def _handle_job(self, srv: _DashboardServer, job_id: str, raw_offset: str) -> None:
        """One job's poll reply from *raw_offset* (an ABSOLUTE line index)."""
        self._reply_json(queries.job_snapshot(srv.handle, job_id, raw_offset))

    def _handle_experiment_source(self, srv: _DashboardServer, name: str) -> None:
        """One experiment's raw YAML — what UI-1's editor opens with.

        The cap is this transport's (:data:`_MAX_SOURCE_BYTES`, also the save
        cap), read at call time. The reply carries the digest the editor saves
        against, and ``null`` for a truncated read (``queries.experiment_source``).
        """
        self._reply_json(queries.experiment_source(srv.handle, name, max_bytes=_MAX_SOURCE_BYTES))

    def _handle_report(self, srv: _DashboardServer, name: str) -> None:
        """``GET /experiment/<name>`` — the full report page, behind Open (DASH-5).

        The SAME payload + bundle ``abk run --report`` writes
        (``build_report_payload`` → ``render_report_html``), rendered on demand
        for ONE experiment rather than read off disk: a `reports/` file exists
        only if someone passed ``--report``, and it would be as old as that run.
        Nothing is written; the page is built and streamed.

        This is the one place the dashboard reaches for ``build_report_payload``,
        and it does not weaken ``overview.py``'s rule against it — a ROW must be
        the readout's own cheap verdict, while this route's whole job is to be
        byte-for-byte the report an operator would otherwise generate.

        The payload is built under the pool's one connection
        (``queries.report_payload``), so a slow render queues the row fills
        behind it; the BAKE is outside it — the lock guards the connection, not
        the CPU.
        """
        payload = queries.report_payload(srv.handle, name)
        self._reply_html(render_report_html(payload))

    # -- POST handlers: spawn `abk`, never do the work ------------------------

    def _handle_run(self, srv: _DashboardServer, body: bytes) -> None:
        """``POST /api/run`` — the whole experiment, or ONE of its metrics."""
        payload = _load_json(body)
        _reject_unknown_fields(payload, {"select", "metric"})
        name = _target_name(srv, payload)
        metric = _string_field(payload, "metric", required=False)
        self._reply_json(
            actions.spawn_run(srv.handle, _LOCAL_WEB, name, metric, prefix=_CLI_PREFIX)
        )

    def _handle_pipeline_job(
        self,
        srv: _DashboardServer,
        body: bytes,
        spawn: Callable[..., dict[str, Any]],
    ) -> None:
        """``POST /api/unlock`` and ``POST /api/clean`` — same shape as run."""
        payload = _load_json(body)
        _reject_unknown_fields(payload, {"select"})
        name = _target_name(srv, payload)
        self._reply_json(spawn(srv.handle, _LOCAL_WEB, name, prefix=_CLI_PREFIX))

    def _handle_explore(self, srv: _DashboardServer, body: bytes) -> None:
        """``POST /api/explore`` — spawn a cockpit and hand back its URL.

        A long request by design: it holds the response until the cockpit
        prints its URL, up to ``explore_url_timeout`` for the caller that
        spawned it and :data:`_EXPLORE_DEDUP_WAIT` for a repeat click
        (``actions.spawn_explore``).
        """
        payload = _load_json(body)
        _reject_unknown_fields(payload, {"select"})
        name = _target_name(srv, payload)
        self._reply_json(
            actions.spawn_explore(
                srv.handle,
                _LOCAL_WEB,
                name,
                prefix=_CLI_PREFIX,
                url_timeout=srv.explore_url_timeout,
                dedup_wait=_EXPLORE_DEDUP_WAIT,
            )
        )

    # -- POST handlers: edit a YAML, then re-resolve (UI-1) --------------------

    def _handle_save(self, srv: _DashboardServer, body: bytes) -> None:
        """``POST /api/experiment/save`` — overwrite one experiment's YAML.

        The experiment is addressed by NAME through the served index, exactly
        like the read route — no client-supplied path ever reaches the
        filesystem. ``actions.save_experiment`` owns the refusals (a live job,
        a stale digest, a file over the editing cap) and the write.
        """
        payload = _load_json(body)
        _reject_unknown_fields(payload, {"select", "text", "digest", "force"})
        name = _target_name(srv, payload)
        text = _text_field(payload, "text")
        digest = _string_field(payload, "digest", required=False)
        force = _flag_field(payload, "force")
        self._reply_json(
            actions.save_experiment(
                srv.handle,
                _LOCAL_WEB,
                name,
                text,
                digest=digest,
                force=force,
                max_bytes=_MAX_SOURCE_BYTES,
            )
        )

    def _handle_create(self, srv: _DashboardServer, body: bytes) -> None:
        """``POST /api/experiment/create`` — a new experiment YAML.

        ``folder`` optionally puts it in a subdirectory of ``paths.experiments``;
        the file name comes from the config's own ``name:``.
        """
        payload = _load_json(body)
        _reject_unknown_fields(payload, {"text", "folder", "force"})
        text = _text_field(payload, "text")
        folder = _string_field(payload, "folder", required=False) or ""
        force = _flag_field(payload, "force")
        self._reply_json(
            actions.create_experiment(srv.handle, _LOCAL_WEB, text, folder=folder, force=force)
        )

    def _handle_delete(self, srv: _DashboardServer, body: bytes) -> None:
        """``POST /api/experiment/delete`` — archive the YAML, then remove it.

        Only the file goes; the reply says the persisted rows stay until
        ``abk clean --orphaned-experiments`` (``actions.delete_experiment``).
        """
        payload = _load_json(body)
        _reject_unknown_fields(payload, {"select", "digest"})
        name = _target_name(srv, payload)
        digest = _string_field(payload, "digest", required=False)
        self._reply_json(actions.delete_experiment(srv.handle, _LOCAL_WEB, name, digest=digest))

    def _handle_reload(self, srv: _DashboardServer, body: bytes) -> None:
        """``POST /api/reload`` — re-read the project's configs from disk.

        The manual form of what every editor route does implicitly, and the
        M11 "reload configs affordance" follow-up.
        """
        _reject_unknown_fields(_load_json(body) if body.strip() else {}, set())
        self._reply_json(actions.reload_selection(srv.handle, _LOCAL_WEB))

    def _handle_stop(self, srv: _DashboardServer, job_id: str) -> None:
        """``POST /api/job/<id>/stop`` — SIGTERM now, SIGKILL after the grace.

        Unknown id is a 404 (the id is in the path, like ``GET
        /api/job/<id>``); a job that is no longer running is a 400.
        """
        self._reply_json(actions.stop_job(srv.handle, _LOCAL_WEB, job_id))


_relative = serialize.relative
_json_default = serialize.json_default


def render_report_html(payload: dict[str, Any]) -> str:
    """The report bake — the ONE renderer ``abk run --report`` uses.

    A thin re-export so the route (and its tests) never hold a second import
    path, and so the bake stays outside the pooled connection.
    """
    from abkit.reporting import render_report_html as bake

    return bake(payload)


def _boot_payload(
    *,
    project: ProjectConfig,
    project_root: Path,
    experiments: Sequence[tuple[Path, ExperimentConfig]],
    initial_window: str,
    profile: str | None,
) -> dict[str, Any]:
    """The ``GET /`` shell payload: metadata only — no statistics, no token.

    Every verdict, effect and sparkline arrives later over ``/api/stats``, so
    the page renders instantly on a project with a hundred experiments and a
    cold warehouse. The token is not baked (the client reads it from
    ``location.search``): the same served HTML then works whatever port was
    bound, and the page is not a credential at rest.
    """
    return {
        "project": project.name,
        "profile": profile,
        "version": __version__,
        "initial_window": initial_window,
        "window_presets": window_preset_order(),
        "generated_at": _ms(now_utc_naive()),
        "experiments": build_overview_boot_entries(project_root, experiments, project=project),
    }


def build_dashboard_server(
    *,
    project: ProjectConfig,
    project_root: Path,
    experiments: Sequence[tuple[Path, ExperimentConfig]],
    tables: InternalTablesManager,
    initial_window: str = DEFAULT_WINDOW_PRESET,
    profile: str | None = None,
    jobs: JobManager | None = None,
    metrics: Mapping[str, MetricConfig] | None = None,
    manager: BaseDatabaseManager | None = None,
    selectors: Sequence[str] = (),
    excludes: Sequence[str] = (),
    echo: Callable[[str], None] = print,
) -> tuple[_DashboardServer, str]:
    """Construct (without running) the dashboard server; return ``(server, url)``.

    The bound port is known only after construction, so the page is rendered
    ONCE post-bind, exactly like ``build_explore_server`` — but no URLs are
    baked into the payload (see :func:`_boot_payload`).

    *metrics* and *manager* feed ``GET /experiment/<name>`` (DASH-5's Open
    button): the metric configs become the report's metric descriptions, and the
    manager — the SAME one *tables* wraps, used only under ``db_lock`` — lets the
    no-copy default snapshot the live cohort for the SRM chip's observed counts.
    Both are optional and both degrade in the open (:func:`_report_payload`).

    *selectors* / *excludes* are the ``--select``/``--exclude`` this cockpit was
    started with, and they exist for exactly one reason: UI-1's reload has to
    re-resolve the SAME selection the caller resolved, or an edit would silently
    widen the page to the whole project. Left empty (the tests' default, and
    ``abk dashboard`` with no selector) they mean "everything", which is
    ``select_experiments``' own default — so a reload of an unfiltered cockpit
    is faithful without the CLI having to spell it.

    Raises :class:`~abkit.tuning.overview.UnknownWindowPreset` for an unknown
    *initial_window* — at boot, where the operator typed it, never as N broken
    rows later — and ``ValueError`` for a selection with a duplicated
    experiment name.
    """
    validate_window_preset(initial_window)  # before a socket exists to leak
    server = _DashboardServer(("127.0.0.1", 0), _Handler)
    try:
        token = secrets.token_urlsafe(16)
        port = int(server.server_address[1])
        server.token = token
        server.initial_window = initial_window
        server.echo = echo
        # m17 APP-1: the project state is a control-layer handle. Its pool is
        # the ONE pair this caller opened, guarded by the server's own db_lock
        # (K=1, D12), so every pooled read still serializes on that lock.
        server.handle = ProjectHandle.for_dashboard(
            project=project,
            project_root=project_root,
            tables=tables,
            manager=manager,
            db_lock=server.db_lock,
            jobs=jobs if jobs is not None else JobManager(),
            profile=profile,
            selectors=selectors,
            excludes=excludes,
            metrics=metrics,
        )
        server.handle.on_selection_installed = server.rebake
        server.set_experiments(experiments)
        server.rebake()
    except BaseException:
        # The port is already bound by now, so every post-bind failure — a
        # duplicated name, a config whose window will not resolve, a bundle read
        # — would otherwise leave a listening socket nobody holds a handle to.
        server.server_close()
        raise
    return server, f"http://127.0.0.1:{port}/?token={token}"


def serve_dashboard(
    *,
    project: ProjectConfig,
    project_root: Path,
    experiments: Sequence[tuple[Path, ExperimentConfig]],
    tables: InternalTablesManager,
    initial_window: str = DEFAULT_WINDOW_PRESET,
    profile: str | None = None,
    jobs: JobManager | None = None,
    metrics: Mapping[str, MetricConfig] | None = None,
    manager: BaseDatabaseManager | None = None,
    selectors: Sequence[str] = (),
    excludes: Sequence[str] = (),
    open_browser: bool = True,
    echo: Callable[[str], None] = print,
    on_ready: Callable[[str], None] | None = None,
) -> None:
    """Serve the dashboard until Ctrl-C; every spawned job is stopped on exit.

    Unlike ``serve_explore`` there is no terminal action and no return value:
    the dashboard has nothing to apply, so it never shuts itself down (delta 2
    in the module docstring). ``KeyboardInterrupt`` is the only exit, and the
    ``finally`` tears the job registry down — a spawned ``abk run`` must not
    outlive the cockpit that started it, untracked and still holding the
    pipeline lock.

    ``daemon_threads`` means ``server_close()`` does not join handler threads,
    so a Ctrl-C landing mid-read returns while that read is still running: the
    caller closing its DB manager can then make the thread fail, which
    :meth:`_DashboardServer.handle_error` reports as one line. Waiting the read
    out instead would trade a rare cosmetic line for a Ctrl-C that hangs for as
    long as the slowest query — the wrong trade for a cockpit.
    """
    server, url = build_dashboard_server(
        project=project,
        project_root=project_root,
        experiments=experiments,
        tables=tables,
        initial_window=initial_window,
        profile=profile,
        jobs=jobs,
        metrics=metrics,
        manager=manager,
        selectors=selectors,
        excludes=excludes,
        echo=echo,
    )
    if on_ready is not None:
        on_ready(url)
    echo(f"  Dashboard: {url}")
    echo("  Open the URL above if no browser opens. Ctrl-C to stop.")
    if open_browser:
        try:
            with _quiet_stderr():
                webbrowser.open(url)
        except Exception:  # noqa: BLE001 — the URL is printed; a launcher is a bonus
            pass
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        echo("")
        echo("  Stopping — terminating any jobs the dashboard spawned…")
    finally:
        server.jobs.shutdown()
        server.server_close()
        echo("  Stopped.")

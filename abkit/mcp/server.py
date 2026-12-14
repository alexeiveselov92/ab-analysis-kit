"""The stdio MCP door — ``abk mcp`` (m17 APP-3).

A window over one or more abkit projects on THIS machine, for an agent running
beside the analyst (Claude Code, a desktop client). Every tool is a thin
closure over :mod:`abkit.control.reads`, described and annotated by
:mod:`abkit.mcp.declarations`, and registered only if that table declares it for
this door.

**One error path** (m17 §7 item 10). An expected failure — every
:class:`~abkit.control.errors.ControlError`, which ``control.reads`` also makes
out of a planning refusal — becomes a tool error carrying its message, so the
agent sees why. Anything else is a server bug: the agent gets only its TYPE
("internal error (KeyError)"), and the traceback goes to the server's stderr.
An unexpected exception's text is whatever the failing code put in it — a file
path, a SQL fragment, a value from the warehouse — and nothing vetted it for a
reply. (FastMCP prefixes every tool error with "Error executing tool <name>:";
the text after it is this door's.)

**Isolation.** Nothing in the pipeline, the stats core, ``abkit.cli.main``,
``abkit.control`` or ``abkit.planning`` imports this package, and the ``mcp``
SDK is imported lazily, here, only when a server is built. It is gated by
``tests/mcp/test_isolation.py``. Without the ``[serve]`` extra, ``abk mcp``
fails before it opens any project or database.

**Read-only unless the hosted door is switched.** The stdio door serves reads
only (``readOnlyHint``). The hosted door adds the write set (jobs, unlock,
clean, refresh) under ``--enable-writes`` and the proposal tools under
``--config-writes`` too, each behind a role (APP-5/APP-6); the server's
instructions say which of the two an agent is talking to.
"""

from __future__ import annotations

import io
import os
import sys
import threading
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from abkit.mcp.declarations import BY_NAME, Door, for_door
from abkit.mcp.errors import McpDependencyMissing

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from abkit.control.registry import ProjectRegistry

_READ_ONLY = (
    "\n\nNothing here writes: change files with your own tools and run, validate or "
    "explore an experiment with the `abk` CLI."
)
_WRITES = (
    "\n\nThis server also writes, each tool behind your role: `run_experiment` and "
    "`run_validate` start real `abk` jobs (poll `get_job` for the outcome), "
    "`unlock`/`clean` take a `preview_*` confirmation first, and `refresh_project` "
    "fast-forwards the served checkout (when the server has one)."
)
_PROPOSALS = (
    " Config changes are PROPOSED (`propose_experiment_*`): read the reply's "
    "`mode` — a `pr` proposal is a pull request and changes nothing served until "
    "it is merged and `refresh_project` runs."
)


def instructions_for(writes: Any, web_urls: Sequence[str] = ()) -> str:
    """The server's instructions: true for THIS door's tool set (APP-9 review —
    the hosted write door used to tell agents that nothing here writes).

    The body is the agent guides' own short summary (``abkit/agent/
    instructions.md``), so it ships and changes with the installed version.
    """
    from abkit import agent  # noqa: PLC0415

    base = agent.instructions() + _web_note(web_urls)
    if writes is None:
        return base + _READ_ONLY
    text = base + _WRITES
    if getattr(writes, "config_store", None) is not None:
        text += _PROPOSALS
    return text


def _web_note(web_urls: Sequence[str]) -> str:
    """A server with a web says so: an agent that was never told answered "abkit has
    no UI" and sent people to dashboards and raw YAML instead."""
    if not web_urls:
        return ""
    return (
        "\n\nPeople read the same experiments in a browser: "
        + " · ".join(web_urls)
        + " . Every experiment and metric reply carries its page's `url`: when someone "
        "asks where to look, or for a link, give that `url`."
    )


def fastmcp_class() -> type[FastMCP]:
    """Import ``FastMCP`` lazily, raising a friendly error when the SDK is absent."""
    try:
        from mcp.server.fastmcp import FastMCP  # noqa: PLC0415
    except ImportError as exc:
        raise McpDependencyMissing(
            "the MCP server needs the serve extra — install it: "
            "pip install 'ab-analysis-kit[serve]'"
        ) from exc
    return FastMCP


@dataclass(frozen=True)
class CallPolicy:
    """How a door bounds and attributes a call (the hosted door's, m17 D4/D12).

    The stdio door uses the default: no timeout, no identity, no budget — one
    operator on their own machine. ``abk serve`` supplies all four.
    """

    #: Seconds before a call is abandoned with a tool error. The worker
    #: thread keeps running (a DB call cannot be killed mid-flight) until the
    #: connection's server-side statement timeout ends it.
    timeout: float | None = None
    #: Who is calling, read per request (the gateway's identity header).
    identity: Callable[[], str | None] = lambda: None
    #: Called before a ``warehouse_cost`` tool runs; raises a ``ControlError``
    #: to refuse it (a per-identity budget).
    admit: Callable[[str, str | None], None] | None = None
    #: One line per call (``[serve] <tool> actor=<who>``).
    log: Callable[[str], None] | None = None
    #: A cap on running worker threads, abandoned ones included: any object
    #: with ``try_enter() -> bool`` and ``leave()`` (``abkit.serve.budget.
    #: InflightLimit``). Over it a call is refused at once.
    inflight: Any = None


def build_server(
    registry: ProjectRegistry,
    *,
    door: Door = "stdio",
    policy: CallPolicy | None = None,
    files_root: str | Path | None | Literal[False] = None,
    writes: Any = None,
    **fastmcp_settings: Any,
) -> FastMCP:
    """A FastMCP server serving exactly the tools *door* is declared for.

    *policy* bounds and attributes each call (the hosted door's). *files_root*
    confines the stdio door's local file tools (default: the cwd at build;
    ``False``: no root, the file tools refuse — a project-less ``abk mcp``).
    *writes* (an ``abkit.control.writes.WriteContext``) registers the write set
    (APP-5) — only the hosted door passes one, and only under --enable-writes.
    *fastmcp_settings* go to FastMCP itself (the hosted door's stateless HTTP
    transport).
    """
    import anyio  # noqa: PLC0415 - an SDK dependency, imported with it
    from mcp.server.fastmcp.exceptions import ToolError  # noqa: PLC0415
    from mcp.types import ToolAnnotations  # noqa: PLC0415

    from abkit.control import ControlError, NotReadyError, local_files, reads  # noqa: PLC0415
    from abkit.mcp import knowledge  # noqa: PLC0415

    server = fastmcp_class()(
        name="abkit",
        instructions=instructions_for(
            writes, [h.web_url for h in registry.handles if h.web_url is not None]
        ),
        log_level="WARNING",
        **fastmcp_settings,
    )
    policy = policy or CallPolicy()

    def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except ControlError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            raise ToolError(
                f"internal error ({type(exc).__name__}) — the server log has the details"
            ) from exc

    async def run(
        tool: str, thunk: Callable[[], Any], cancelled: threading.Event | None = None
    ) -> Any:
        # Off the event loop: FastMCP runs a SYNC tool inline, so a slow plan
        # would stall pings and cancellation for the whole session.
        who = policy.identity()
        if policy.log is not None:
            policy.log(f"  [serve] {tool} actor={who or 'anonymous'}")
        if policy.admit is not None and BY_NAME[tool].warehouse_cost:
            try:
                policy.admit(tool, who)
            except ControlError as exc:
                raise ToolError(str(exc)) from exc
        limit = policy.inflight
        if limit is not None and not limit.try_enter():
            raise ToolError(
                f"{tool}: this server is busy (too many calls still running) — retry shortly"
            )

        def work() -> Any:
            try:
                return call(thunk)
            finally:
                if limit is not None:
                    limit.leave()  # by the THREAD: an abandoned one still counts

        if policy.timeout is None:
            return await anyio.to_thread.run_sync(work)
        try:
            with anyio.fail_after(policy.timeout):
                # abandon_on_cancel: without it the timeout cannot fire until the
                # thread returns, which is the stall it exists to prevent (D12).
                return await anyio.to_thread.run_sync(work, abandon_on_cancel=True)
        except TimeoutError as exc:
            # Only the deadline can land here: a TimeoutError raised INSIDE the
            # work (a driver's socket timeout) is already a ToolError — `call`
            # maps every exception the thunk raises.
            if cancelled is not None:
                # A WRITE: the abandoned thread may be past its last check and
                # spawning right now. Tell it to stop if it is not, and tell the
                # caller the truth — "retry" could repeat a destructive action
                # (m17 D12, review #10).
                cancelled.set()
                raise ToolError(
                    f"{tool} did not finish within {policy.timeout:g}s — it MAY already "
                    "have taken effect: check list_jobs (a job) or get_experiment_source "
                    "(a config change) before retrying; a refresh is safe to repeat"
                ) from exc
            raise ToolError(
                f"{tool} did not finish within {policy.timeout:g}s — narrow the request "
                "(one metric, a shorter window) and retry"
            ) from exc

    def handle(project: str | None) -> Any:
        # Called INSIDE `run`'s `call`, so an unknown project's NotFoundError
        # is mapped there, once — wrapping it here too would turn it into an
        # "internal error (ToolError)".
        return registry.get(project)

    async def list_projects() -> dict[str, Any]:
        return await run("list_projects", registry.list_projects)

    async def list_guides() -> dict[str, Any]:
        return await run("list_guides", knowledge.list_guides)

    async def get_guide(topic: str, section: str | None = None) -> dict[str, Any]:
        return await run("get_guide", lambda: knowledge.get_guide(topic, section))

    async def query_guides(query: str, limit: int = 8) -> dict[str, Any]:
        return await run("query_guides", lambda: knowledge.search_guides(query, limit))

    async def get_config_check(yaml: str, kind: str = "experiment") -> dict[str, Any]:
        return await run("get_config_check", lambda: knowledge.get_config_check(yaml, kind))

    async def list_experiments(project: str | None = None) -> dict[str, Any]:
        return await run("list_experiments", lambda: reads.list_experiments(handle(project)))

    async def get_experiment(name: str, project: str | None = None) -> dict[str, Any]:
        return await run("get_experiment", lambda: reads.get_experiment(handle(project), name))

    async def get_readout(name: str, project: str | None = None) -> dict[str, Any]:
        return await run("get_readout", lambda: reads.get_readout(handle(project), name))

    async def query_series(
        name: str,
        metric: str,
        pair: list[str] | None = None,
        limit: int = 100,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await run(
            "query_series",
            lambda: reads.query_series(handle(project), name, metric, pair=pair, limit=limit),
        )

    async def get_calibration(name: str, project: str | None = None) -> dict[str, Any]:
        return await run("get_calibration", lambda: reads.get_calibration(handle(project), name))

    async def get_traffic_check(name: str, project: str | None = None) -> dict[str, Any]:
        return await run(
            "get_traffic_check", lambda: reads.get_traffic_check(handle(project), name)
        )

    async def list_metrics(project: str | None = None) -> dict[str, Any]:
        return await run("list_metrics", lambda: reads.list_metrics(handle(project)))

    async def get_metric(name: str, project: str | None = None) -> dict[str, Any]:
        return await run("get_metric", lambda: reads.get_metric(handle(project), name))

    async def get_results_overview(name: str, project: str | None = None) -> dict[str, Any]:
        return await run(
            "get_results_overview", lambda: reads.get_results_overview(handle(project), name)
        )

    async def query_metric_history(name: str, project: str | None = None) -> dict[str, Any]:
        return await run(
            "query_metric_history", lambda: reads.query_metric_history(handle(project), name)
        )

    async def list_audiences(project: str | None = None) -> dict[str, Any]:
        return await run("list_audiences", lambda: reads.list_audiences(handle(project)))

    async def get_audience(name: str, project: str | None = None) -> dict[str, Any]:
        return await run("get_audience", lambda: reads.get_audience(handle(project), name))

    async def query_audience_inflow(
        name: str, days: int = 28, timezone: str = "UTC", project: str | None = None
    ) -> dict[str, Any]:
        return await run(
            "query_audience_inflow",
            lambda: reads.query_audience_inflow(
                handle(project), name, days=days, timezone=timezone
            ),
        )

    async def plan_experiment(
        name: str,
        metric: str | None = None,
        mde: float | None = None,
        power: float | None = None,
        alpha: float | None = None,
        baselines: dict[str, dict[str, float]] | None = None,
        from_history: str | None = None,
        arrival_rate: float | None = None,
        audience: str | None = None,
        traffic_share: float | None = None,
        forecast: dict[str, Any] | None = None,
        history_until: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await run(
            "plan_experiment",
            lambda: reads.plan_experiment(
                handle(project),
                name,
                metric=metric,
                mde=mde,
                power=power,
                alpha=alpha,
                baselines=baselines or {},
                from_history=from_history,
                arrival_rate=arrival_rate,
                audience=audience,
                traffic_share=traffic_share,
                forecast=forecast,
                history_until=history_until,
            ),
        )

    async def plan_draft(
        draft: dict[str, Any],
        metric: str | None = None,
        mde: float | None = None,
        power: float | None = None,
        alpha: float | None = None,
        baselines: dict[str, dict[str, float]] | None = None,
        arrival_rate: float | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await run(
            "plan_draft",
            lambda: reads.plan_draft(
                handle(project),
                draft,
                metric=metric,
                mde=mde,
                power=power,
                alpha=alpha,
                baselines=baselines or {},
                arrival_rate=arrival_rate,
            ),
        )

    async def plan_metric_candidates(
        draft: dict[str, Any],
        metrics: list[str],
        power: float | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await run(
            "plan_metric_candidates",
            lambda: reads.plan_metric_candidates(handle(project), draft, metrics, power=power),
        )

    async def get_method_settings(
        name: str, metric: str, project: str | None = None
    ) -> dict[str, Any]:
        return await run(
            "get_method_settings",
            lambda: reads.get_method_settings(handle(project), name, metric),
        )

    async def get_settings_check(
        settings: dict[str, Any], signature: str | None = None, project: str | None = None
    ) -> dict[str, Any]:
        return await run(
            "get_settings_check",
            lambda: reads.get_settings_check(handle(project), settings, signature),
        )

    async def get_unit_query(
        name: str, metric: str, at: str | None = None, project: str | None = None
    ) -> dict[str, Any]:
        return await run(
            "get_unit_query",
            lambda: reads.get_unit_query(handle(project), name, metric, at=at),
        )

    if files_root is False:
        root: Any = None  # project-less `abk mcp` without --files-root
    else:
        root = Path(files_root) if files_root is not None else Path.cwd()

    def files() -> Path:
        if root is None:
            raise NotReadyError(
                "this server has no files root: start `abk mcp` inside a project, or "
                "pass --files-root <dir>, to compare a local file"
            )
        return root

    async def get_file_info(path: str) -> dict[str, Any]:
        return await run("get_file_info", lambda: local_files.get_file_info(files(), path))

    async def query_file_comparison(
        path: str,
        settings: dict[str, Any] | None = None,
        signature: str | None = None,
        columns: dict[str, str] | None = None,
        stratum_type: str | None = None,
        covariate_file: str | None = None,
        sidecar: str | None = None,
    ) -> dict[str, Any]:
        return await run(
            "query_file_comparison",
            lambda: local_files.query_file_comparison(
                files(),
                path,
                settings=settings,
                signature=signature,
                columns=columns,
                stratum_type=stratum_type,
                covariate_file=covariate_file,
                sidecar=sidecar,
            ),
        )

    async def query_file_segments(
        path: str,
        column: str,
        settings: dict[str, Any] | None = None,
        signature: str | None = None,
        columns: dict[str, str] | None = None,
        stratum_type: str | None = None,
        covariate_file: str | None = None,
        sidecar: str | None = None,
        max_segments: int = local_files.DEFAULT_MAX_SEGMENTS,
    ) -> dict[str, Any]:
        return await run(
            "query_file_segments",
            lambda: local_files.query_file_segments(
                files(),
                path,
                column,
                settings=settings,
                signature=signature,
                columns=columns,
                stratum_type=stratum_type,
                covariate_file=covariate_file,
                sidecar=sidecar,
                max_segments=max_segments,
            ),
        )

    from abkit.control import writes as write_ops  # noqa: PLC0415

    def write(
        tool: str, fn: Callable[..., Any], project: str | None, *args: Any, **kwargs: Any
    ) -> Any:
        who = policy.identity()
        cancelled = threading.Event()
        return run(
            tool,
            lambda: fn(handle(project), writes, who, *args, cancelled=cancelled, **kwargs),
            cancelled,
        )

    def read(tool: str, fn: Callable[..., Any], project: str | None, *args: Any) -> Any:
        who = policy.identity()
        return run(tool, lambda: fn(handle(project), writes, who, *args))

    async def run_experiment(
        name: str, metric: str | None = None, project: str | None = None
    ) -> dict[str, Any]:
        return await write("run_experiment", write_ops.run_experiment, project, name, metric)

    async def run_validate(
        name: str, metric: str | None = None, project: str | None = None
    ) -> dict[str, Any]:
        return await write("run_validate", write_ops.run_validate, project, name, metric)

    async def preview_unlock(
        name: str, abandon_jobs: list[str] | None = None, project: str | None = None
    ) -> dict[str, Any]:
        return await read("preview_unlock", write_ops.preview_unlock, project, name, abandon_jobs)

    async def unlock(name: str, confirm_token: str, project: str | None = None) -> dict[str, Any]:
        return await write("unlock", write_ops.unlock, project, name, confirm_token)

    async def preview_clean(
        name: str, abandon_jobs: list[str] | None = None, project: str | None = None
    ) -> dict[str, Any]:
        return await write(
            "preview_clean", write_ops.preview_clean, project, name, abandon_jobs=abandon_jobs
        )

    async def clean(name: str, confirm_token: str, project: str | None = None) -> dict[str, Any]:
        return await write("clean", write_ops.clean, project, name, confirm_token)

    async def refresh_project(project: str | None = None) -> dict[str, Any]:
        return await write("refresh_project", write_ops.refresh_project, project)

    async def get_experiment_source(name: str, project: str | None = None) -> dict[str, Any]:
        return await read("get_experiment_source", write_ops.get_experiment_source, project, name)

    async def list_proposals(
        limit: int = 20, cursor: str | None = None, project: str | None = None
    ) -> dict[str, Any]:
        return await read("list_proposals", write_ops.list_proposals, project, limit, cursor)

    async def propose_experiment_change(
        name: str, yaml: str, base_digest: str, project: str | None = None
    ) -> dict[str, Any]:
        return await write(
            "propose_experiment_change",
            write_ops.propose_experiment_change,
            project,
            name,
            yaml,
            base_digest,
        )

    async def propose_experiment_create(
        yaml: str,
        folder: str = "",
        assignment_query: str | None = None,
        assignment_query_file: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await write(
            "propose_experiment_create",
            write_ops.propose_experiment_create,
            project,
            yaml,
            folder,
            assignment_query,
            assignment_query_file,
        )

    async def preview_delete_experiment(name: str, project: str | None = None) -> dict[str, Any]:
        return await read(
            "preview_delete_experiment", write_ops.preview_delete_experiment, project, name
        )

    async def propose_experiment_delete(
        name: str, confirm_token: str, project: str | None = None
    ) -> dict[str, Any]:
        return await write(
            "propose_experiment_delete",
            write_ops.propose_experiment_delete,
            project,
            name,
            confirm_token,
        )

    async def get_job(job_id: str, project: str | None = None) -> dict[str, Any]:
        return await read("get_job", write_ops.get_job, project, job_id)

    async def list_jobs(limit: int = 20, project: str | None = None) -> dict[str, Any]:
        return await read("list_jobs", write_ops.list_jobs, project, limit)

    implementations: dict[str, Callable[..., Any]] = {
        fn.__name__: fn
        for fn in (
            list_projects,
            list_guides,
            get_guide,
            query_guides,
            get_config_check,
            list_experiments,
            get_experiment,
            get_readout,
            query_series,
            get_results_overview,
            query_metric_history,
            get_calibration,
            get_traffic_check,
            list_metrics,
            get_metric,
            list_audiences,
            get_audience,
            query_audience_inflow,
            plan_experiment,
            plan_draft,
            plan_metric_candidates,
            get_method_settings,
            get_settings_check,
            get_unit_query,
            get_file_info,
            query_file_comparison,
            query_file_segments,
            run_experiment,
            run_validate,
            preview_unlock,
            unlock,
            preview_clean,
            clean,
            get_job,
            list_jobs,
            refresh_project,
            get_experiment_source,
            list_proposals,
            propose_experiment_change,
            propose_experiment_create,
            preview_delete_experiment,
            propose_experiment_delete,
        )
    }
    proposals = writes is not None and getattr(writes, "config_store", None) is not None
    for declaration in for_door(door, writes=writes is not None, proposals=proposals):
        implementation = implementations.get(declaration.name)
        if implementation is None:
            raise McpDependencyMissing(  # a table/door mismatch is a packaging bug
                f"tool {declaration.name!r} is declared for the {door} door but not implemented"
            )
        server.add_tool(
            implementation,
            name=declaration.name,
            description=declaration.description,
            annotations=ToolAnnotations(
                readOnlyHint=declaration.read,
                destructiveHint=declaration.destructive,
                openWorldHint=False,
            ),
        )
    knowledge.register_knowledge(server)
    return server


def run_stdio(
    registry: ProjectRegistry,
    *,
    banner: Callable[[str], None] | None = None,
    files_root: str | Path | None | Literal[False] = None,
) -> None:
    """Serve *registry* over stdio until the client closes the pipe.

    **stdout is the protocol, and nothing else may reach it.** A stray
    ``print`` from library code during a tool call — a warning dump, a
    debugging line — would be glued onto the next JSON-RPC message (a large one
    flushes without its newline), and the client would drop that response and
    hang. So the protocol gets its OWN duplicate of file descriptor 1, then fd
    1 and ``sys.stdout`` are pointed at stderr: anything else that writes "to
    stdout" — Python or C — lands in the server's log instead.
    """
    import anyio  # noqa: PLC0415
    from mcp.server.stdio import stdio_server  # noqa: PLC0415

    server = build_server(registry, door="stdio", files_root=files_root)
    line = (
        f"abk MCP server (stdio, read-only): projects={registry.names} "
        f"tools={len(for_door('stdio'))}"
    )
    (banner or (lambda text: print(text, file=sys.stderr, flush=True)))(line)

    sys.stdout.flush()
    protocol_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    protocol_out = io.TextIOWrapper(os.fdopen(protocol_fd, "wb"), encoding="utf-8")
    protocol_in = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")

    async def serve() -> None:
        async with stdio_server(
            stdin=anyio.wrap_file(protocol_in), stdout=anyio.wrap_file(protocol_out)
        ) as (read_stream, write_stream):
            lowlevel = server._mcp_server  # noqa: SLF001 — FastMCP's own run_stdio_async, re-wired
            await lowlevel.run(read_stream, write_stream, lowlevel.create_initialization_options())

    anyio.run(serve)

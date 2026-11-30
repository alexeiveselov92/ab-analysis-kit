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

**Read-only by construction.** Every tool this door serves is a read
(``readOnlyHint``). Writes (jobs, proposals) arrive with the hosted door's
roles in APP-5/APP-6.
"""

from __future__ import annotations

import sys
import traceback
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from abkit.mcp.declarations import Door, for_door
from abkit.mcp.errors import McpDependencyMissing

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from abkit.control.registry import ProjectRegistry

INSTRUCTIONS = (
    "Read access to abkit A/B experiment projects: experiment declarations, "
    "verdicts and rollups, the cumulative series behind them, A/A calibration, "
    "the metric library, and pre-launch planning (sizing an existing experiment, "
    "planning a draft, ranking candidate primary metrics). Start with "
    "`list_projects`. Nothing here writes: to run, validate or edit an "
    "experiment, use the `abk` CLI. A verdict is a decision only for a "
    "`vs_control` pair; planning numbers are per CONTROL arm unless a field says "
    "total."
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


def build_server(registry: ProjectRegistry, *, door: Door = "stdio") -> FastMCP:
    """A FastMCP server serving exactly the tools *door* is declared for."""
    from mcp.server.fastmcp.exceptions import ToolError  # noqa: PLC0415
    from mcp.types import ToolAnnotations  # noqa: PLC0415

    from abkit.control import ControlError, reads  # noqa: PLC0415

    server = fastmcp_class()(name="abkit", instructions=INSTRUCTIONS, log_level="WARNING")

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

    def handle(project: str | None) -> Any:
        return call(registry.get, project)

    def list_projects() -> dict[str, Any]:
        return registry.list_projects()

    def list_experiments(project: str | None = None) -> dict[str, Any]:
        return call(reads.list_experiments, handle(project))

    def get_experiment(name: str, project: str | None = None) -> dict[str, Any]:
        return call(reads.get_experiment, handle(project), name)

    def get_readout(name: str, project: str | None = None) -> dict[str, Any]:
        return call(reads.get_readout, handle(project), name)

    def query_series(
        name: str,
        metric: str,
        pair: list[str] | None = None,
        limit: int = 100,
        project: str | None = None,
    ) -> dict[str, Any]:
        return call(reads.query_series, handle(project), name, metric, pair=pair, limit=limit)

    def get_calibration(name: str, project: str | None = None) -> dict[str, Any]:
        return call(reads.get_calibration, handle(project), name)

    def list_metrics(project: str | None = None) -> dict[str, Any]:
        return call(reads.list_metrics, handle(project))

    def get_metric(name: str, project: str | None = None) -> dict[str, Any]:
        return call(reads.get_metric, handle(project), name)

    def plan_experiment(
        name: str,
        metric: str | None = None,
        mde: float | None = None,
        power: float | None = None,
        alpha: float | None = None,
        baselines: dict[str, dict[str, float]] | None = None,
        from_history: str | None = None,
        arrival_rate: float | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return call(
            reads.plan_experiment,
            handle(project),
            name,
            metric=metric,
            mde=mde,
            power=power,
            alpha=alpha,
            baselines=baselines or {},
            from_history=from_history,
            arrival_rate=arrival_rate,
        )

    def plan_draft(
        draft: dict[str, Any],
        mde: float | None = None,
        power: float | None = None,
        alpha: float | None = None,
        baselines: dict[str, dict[str, float]] | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return call(
            reads.plan_draft,
            handle(project),
            draft,
            mde=mde,
            power=power,
            alpha=alpha,
            baselines=baselines or {},
        )

    def plan_metric_candidates(
        draft: dict[str, Any],
        metrics: list[str],
        power: float | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return call(reads.plan_metric_candidates, handle(project), draft, metrics, power=power)

    implementations: dict[str, Callable[..., Any]] = {
        fn.__name__: fn
        for fn in (
            list_projects,
            list_experiments,
            get_experiment,
            get_readout,
            query_series,
            get_calibration,
            list_metrics,
            get_metric,
            plan_experiment,
            plan_draft,
            plan_metric_candidates,
        )
    }
    for declaration in for_door(door):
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
                destructiveHint=False,
                openWorldHint=False,
            ),
        )
    return server


def run_stdio(registry: ProjectRegistry, *, banner: Callable[[str], None] | None = None) -> None:
    """Serve *registry* over stdio until the client closes the pipe.

    stdout IS the protocol once this starts, so the one startup line goes to
    stderr.
    """
    server = build_server(registry, door="stdio")
    line = (
        f"abk MCP server (stdio, read-only): projects={registry.names} "
        f"tools={len(for_door('stdio'))}"
    )
    (banner or (lambda text: print(text, file=sys.stderr, flush=True)))(line)
    server.run()

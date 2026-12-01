"""``abk mcp`` — the stdio MCP door (m17 APP-3).

The order is the contract. The SDK is probed FIRST, so a missing ``[serve]``
extra fails instantly with the install hint, before any project is parsed or a
database touched (detectkit's finding D). Then every project opens through
``control.load_project`` — an explicit, absolute root, so a relative
``--project`` is resolved HERE, against the operator's cwd. That is the one
place a cwd means something. Then the registry is served on stdio.

stdout belongs to the protocol once the server runs, so every line this command
prints goes to stderr.
"""

from __future__ import annotations

import sys
from pathlib import Path

import click


def _files_root(files_root: str | None, roots: list[Path]) -> Path:
    """Where the local file tools may read — never the whole machine.

    The default is the served project's root, NOT the cwd: a desktop client
    starts a stdio server wherever it likes (``/``, the home directory), and a
    cwd default would then let an agent read any CSV on the laptop. Several
    projects have no single natural root, so they must name one.
    """
    if files_root:
        root = Path(files_root).resolve()
    elif len(roots) == 1:
        root = roots[0]
    else:
        raise click.ClickException(
            "several projects are served — pass --files-root <dir> to say where the "
            "local file tools may read"
        )
    if root == Path(root.anchor) or root == Path.home().resolve():
        raise click.ClickException(
            f"--files-root {root} would let an agent read every file under it — "
            "point it at a project or data directory"
        )
    return root


def run_mcp(
    projects: tuple[str, ...],
    select: tuple[str, ...],
    exclude: tuple[str, ...],
    profile: str | None,
    expose_sql: bool,
    files_root: str | None = None,
) -> None:
    from abkit.config import find_project_root
    from abkit.control import ControlError, ProjectRegistry, load_project
    from abkit.mcp.errors import McpError
    from abkit.mcp.server import fastmcp_class, run_stdio

    try:
        fastmcp_class()
    except McpError as exc:
        raise click.ClickException(str(exc)) from exc

    if projects:
        roots = [Path(project).resolve() for project in projects]
    else:
        found = find_project_root()
        if found is None:
            raise click.ClickException(
                "not inside an abkit project (no abkit_project.yml found up the tree) — "
                "run `abk mcp` from a project, or pass --project <path>"
            )
        roots = [found.resolve()]

    try:
        handles = [
            load_project(root, selectors=select, excludes=exclude, profile=profile)
            for root in roots
        ]
        registry = ProjectRegistry(handles)
    except ControlError as exc:
        raise click.ClickException(str(exc)) from exc
    for handle in handles:
        handle.expose_sql = expose_sql
        for warning in handle.selection_warnings:
            print(f"  ⚠ {handle.name}: {warning}", file=sys.stderr)
    root = _files_root(files_root, roots)
    print(f"  local file tools read under {root}", file=sys.stderr)
    try:
        run_stdio(registry, files_root=root)
    finally:
        registry.close()

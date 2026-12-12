"""``abk mcp`` — the stdio MCP door (m17 APP-3).

The order is the contract. The SDK is probed FIRST, so a missing ``[serve]``
extra fails instantly with the install hint, before any project is parsed or a
database touched (detectkit's finding D). Then every project opens through
``control.load_project`` — an explicit, absolute root, so a relative
``--project`` is resolved HERE, against the operator's cwd. That is the one
place a cwd means something. Then the registry is served on stdio.

Outside a project the server still starts, with an empty registry: the guides
(``list_guides`` …) and the config check work, every project tool answers how
to open one, and the local file tools need ``--files-root``. That is how an
agent helps set the first project up.

stdout belongs to the protocol once the server runs, so every line this command
prints goes to stderr.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import click


def _files_root(files_root: str | None, roots: list[Path]) -> Path | None:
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
    elif not roots:
        return None  # project-less: the file tools refuse until a root is named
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

    roots = _roots(projects, find_project_root)
    if not roots:
        print(
            "  no abkit project here (no abkit_project.yml up the tree): serving the "
            "guides only — create one with `abk init <name>`, then restart with "
            "--project <path>",
            file=sys.stderr,
        )

    try:
        handles = [
            load_project(root, selectors=select, excludes=exclude, profile=profile)
            for root in roots
        ]
        registry = ProjectRegistry(handles, allow_empty=True)
    except ControlError as exc:
        raise click.ClickException(str(exc)) from exc
    for handle in handles:
        handle.expose_sql = expose_sql
        for warning in handle.selection_warnings:
            print(f"  ⚠ {handle.name}: {warning}", file=sys.stderr)
    root = _files_root(files_root, roots)
    if root is not None:
        print(f"  local file tools read under {root}", file=sys.stderr)
    try:
        run_stdio(registry, files_root=root if root is not None else False)
    finally:
        registry.close()


def _roots(projects: tuple[str, ...], find_project_root: Any) -> list[Path]:
    """The project roots to serve: every ``--project``, else the cwd's, else none."""
    if projects:
        return [Path(project).resolve() for project in projects]
    found = find_project_root()
    return [] if found is None else [found.resolve()]


def mcp_server_config(
    projects: tuple[str, ...],
    select: tuple[str, ...],
    exclude: tuple[str, ...],
    profile: str | None,
    expose_sql: bool,
    files_root: str | None,
) -> dict[str, Any]:
    """The ``mcpServers`` entry that starts this server, with absolute paths.

    The ``abk`` next to the running interpreter when there is one (a
    virtualenv's ``bin/``), else the one on ``PATH``, else ``python -m
    abkit.cli.main``. The project is the one ``abk mcp`` would open from here
    (absolute, so the client may start the server anywhere); none outside a
    project, where the server serves the guides only.
    """
    from abkit.config import find_project_root  # noqa: PLC0415

    local = Path(sys.executable).with_name("abk")
    found = str(local) if local.exists() else shutil.which("abk")
    command, args = (found, ["mcp"]) if found else (sys.executable, ["-m", "abkit.cli.main", "mcp"])
    for root in _roots(projects, find_project_root):
        args += ["--project", str(root)]
    for selector in select:
        args += ["--select", selector]
    for selector in exclude:
        args += ["--exclude", selector]
    if profile:
        args += ["--profile", profile]
    if expose_sql:
        args.append("--expose-sql")
    if files_root:
        args += ["--files-root", str(Path(files_root).resolve())]
    return {"mcpServers": {"abkit": {"command": command, "args": args}}}


def print_mcp_config(
    projects: tuple[str, ...],
    select: tuple[str, ...],
    exclude: tuple[str, ...],
    profile: str | None,
    expose_sql: bool,
    files_root: str | None,
) -> None:
    """Print :func:`mcp_server_config` as JSON on stdout (needs no ``serve`` extra)."""
    entry = mcp_server_config(projects, select, exclude, profile, expose_sql, files_root)
    click.echo(json.dumps(entry, indent=2))

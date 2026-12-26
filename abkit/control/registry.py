"""Several projects behind one server: pick the handle a request names (m17 APP-1).

The hosted ``abk serve`` serves *projects*, not a project. Every query and
action takes a ``project`` argument, even when an installation has one. A
:class:`ProjectRegistry` holds one :class:`~abkit.control.project.ProjectHandle`
per project, keyed by its ``abkit_project.yml`` name, and resolves the name a
request carries — or the only project, when there is exactly one and the
request names none. Ported from detectkit's ``control/registry.py``, minus its
row shape: abkit's ``list_projects`` arrives with the read tools (APP-3).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from abkit.control.errors import InvalidRequestError, NotFoundError, NotReadyError
from abkit.control.project import ProjectHandle

#: What every project question answers on a server started outside a project.
NO_PROJECT = (
    "No abkit project is open on this server. The guides still work (list_guides). "
    "Create a project with `abk init <name>`, then restart `abk mcp` inside it or "
    "with --project <path>."
)


def _backend(handle: ProjectHandle) -> str | None:
    """The profile's database type, read off the config (no connection)."""
    if handle.profiles is None:
        return None
    try:
        return str(handle.profiles.get_profile(handle.profile_name).type)
    except Exception:  # noqa: BLE001 — a listing must not fail on one profile
        return None


def _tables_ready(handle: ProjectHandle) -> bool | None:
    """Whether results exist yet (``False`` before the first ``abk run``).

    One cheap probe through the pool, never DDL; ``None`` when there is no
    database or it cannot be reached — a listing reports, it does not fail.
    """
    if handle.pool is None:
        return None
    try:
        with handle.pool.checkout(wait=False) as slot:
            return bool(slot.tables.results_table_exists())
    except Exception:  # noqa: BLE001 — unreachable or busy reads as unknown
        return None


class ProjectRegistry:
    """An ordered, name-unique set of project handles."""

    def __init__(self, handles: Sequence[ProjectHandle], *, allow_empty: bool = False) -> None:
        # Empty only for a project-less `abk mcp`: the guides work, and every
        # project question answers NO_PROJECT instead of a lookup error.
        if not handles and not allow_empty:
            raise InvalidRequestError("no projects configured")
        by_name: dict[str, ProjectHandle] = {}
        for handle in handles:
            if handle.name in by_name:
                other = by_name[handle.name].project_root
                raise InvalidRequestError(
                    f"two projects share the name {handle.name!r} ({other} and "
                    f"{handle.project_root}); project names must be unique per server"
                )
            by_name[handle.name] = handle
        self._by_name = by_name

    @property
    def names(self) -> list[str]:
        return list(self._by_name)

    @property
    def handles(self) -> list[ProjectHandle]:
        return list(self._by_name.values())

    def get(self, name: str | None) -> ProjectHandle:
        """The handle for *name*; with ``None`` or ``""``, the only project."""
        if not self._by_name:
            raise NotReadyError(NO_PROJECT)
        if not name:
            if len(self._by_name) == 1:
                return next(iter(self._by_name.values()))
            raise InvalidRequestError(
                f"this server serves several projects; pass `project` "
                f"(one of: {', '.join(self.names)})"
            )
        handle = self._by_name.get(name)
        if handle is None:
            raise NotFoundError(self._unknown_project(name))
        return handle

    def _unknown_project(self, name: str) -> str:
        """The refusal for a project name nobody serves, naming what *name* IS.

        People name experiments and metrics, almost never projects, and an agent
        passes what it heard as `project`. "unknown project 'winter_sale'" sent a
        real agent hunting through other tools until it gave up; the server knew
        all along that winter_sale is an experiment of the one project it serves.
        """
        known = ", ".join(self.names)
        omit = " (or leave `project` out)" if len(self._by_name) == 1 else ""
        folded = name.casefold()
        for project, handle in self._by_name.items():
            for _path, experiment in handle.served_experiments():
                if experiment.name.casefold() == folded:
                    return (
                        f"{name!r} is not a project: it is an experiment in project "
                        f"{project!r}. Pass project={project!r}{omit} and "
                        f"name={experiment.name!r} — get_readout, get_results_overview "
                        "and get_experiment take it as `name`."
                    )
            for metric in getattr(handle, "metrics", {}) or {}:
                if str(metric).casefold() == folded:
                    return (
                        f"{name!r} is not a project: it is a metric in project {project!r}. "
                        f"Pass project={project!r}{omit} and name={str(metric)!r} to "
                        "get_metric or query_metric_history."
                    )
        return f"unknown project {name!r} (known: {known}). A project holds experiments; pass an experiment's name as `name`."

    def list_projects(self) -> dict[str, Any]:
        """The agent-facing project list: what each project is and whether it has data."""
        from abkit import __version__

        rows = [
            {
                "name": handle.name,
                "experiments": len(handle.served_experiments()),
                "metrics": len(handle.metrics),
                "backend": _backend(handle),
                "tables_ready": _tables_ready(handle),
                "selectors": list(handle.selectors) or ["*"],
            }
            for handle in self._by_name.values()
        ]
        out: dict[str, Any] = {
            "abkit_version": __version__,
            "count": len(rows),
            "default_project": rows[0]["name"] if len(rows) == 1 else None,
            "projects": rows,
        }
        if not rows:
            out["note"] = NO_PROJECT
        return out

    def close(self) -> None:
        """Close every handle's pool and stop its jobs (best effort)."""
        for handle in self._by_name.values():
            for step in (handle.jobs.shutdown, handle.close):
                try:
                    step()
                except Exception:  # noqa: BLE001 — one project must not strand the rest
                    pass

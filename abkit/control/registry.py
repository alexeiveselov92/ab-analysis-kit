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

from abkit.control.errors import InvalidRequestError, NotFoundError
from abkit.control.project import ProjectHandle


class ProjectRegistry:
    """An ordered, name-unique set of project handles."""

    def __init__(self, handles: Sequence[ProjectHandle]) -> None:
        if not handles:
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
        if not name:
            if len(self._by_name) == 1:
                return next(iter(self._by_name.values()))
            raise InvalidRequestError(
                f"this server serves several projects; pass `project` "
                f"(one of: {', '.join(self.names)})"
            )
        handle = self._by_name.get(name)
        if handle is None:
            raise NotFoundError(f"unknown project {name!r} (known: {', '.join(self.names)})")
        return handle

    def list_projects(self) -> dict[str, Any]:
        """The agent-facing project list: what each project is and whether it has data."""
        from abkit import __version__

        rows = [
            {
                "name": handle.name,
                "experiments": len(handle.served_experiments()),
                "metrics": len(handle.metrics),
                "database": handle.pool is not None,
                "selectors": list(handle.selectors) or ["*"],
            }
            for handle in self._by_name.values()
        ]
        return {
            "abkit_version": __version__,
            "count": len(rows),
            "default_project": rows[0]["name"] if len(rows) == 1 else None,
            "projects": rows,
        }

    def close(self) -> None:
        """Close every handle's pool and stop its jobs (best effort)."""
        for handle in self._by_name.values():
            for step in (handle.jobs.shutdown, handle.close):
                try:
                    step()
                except Exception:  # noqa: BLE001 — one project must not strand the rest
                    pass

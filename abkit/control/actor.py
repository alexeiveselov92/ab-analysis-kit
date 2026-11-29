"""Who performed an action, and through which door (m17 APP-1).

Every action in :mod:`abkit.control.actions` takes an :class:`Actor`. The two
doors that exist today are local, single-user tools — ``abk dashboard`` on
``127.0.0.1`` and, from APP-3, stdio ``abk mcp`` — so they pass
:meth:`Actor.local`. The hosted ``abk serve`` (APP-4/APP-5) builds one per
request from the gateway's identity header, checks its role before the action
runs, and records it in the audit log through
:attr:`~abkit.control.project.ProjectHandle.on_action`. Ported from detectkit's
``control/actor.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Via = Literal["web", "mcp", "api", "cli"]


@dataclass(frozen=True)
class Actor:
    """The person (``None`` for a local, unauthenticated tool) and the door."""

    identity: str | None
    via: Via

    @classmethod
    def local(cls, via: Via) -> Actor:
        """The operator of a local tool: no identity, trusted by construction."""
        return cls(identity=None, via=via)

    @property
    def display(self) -> str:
        """A short label for logs: ``alice@example.com via web`` / ``local via web``."""
        return f"{self.identity or 'local'} via {self.via}"

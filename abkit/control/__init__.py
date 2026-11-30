"""The control layer (m17 APP-1): every read and every mutation, behind one seam.

``abk dashboard`` is a *door*: it parses a request, calls this layer, and
renders the answer for its surface (an HTTP response). The stdio ``abk mcp``
(APP-3) and the hosted ``abk serve`` (APP-4) are further doors over the same
calls, so a person in the browser and an agent through an MCP gateway hit the
same validation, the same refusals and — from APP-5 — the same audit trail.

- ``project.py`` — :class:`ProjectHandle` (one project's config, served
  selection, connection pool and job registry), :class:`DbPool`, and
  :func:`load_project` (open a project from an explicit root).
- ``registry.py`` — :class:`ProjectRegistry`, several projects behind one server.
- ``queries.py`` — the reads, each wrapping an existing library seam.
- ``actions.py`` — the mutations, each taking an :class:`Actor`: pipeline jobs
  (spawning the real ``abk`` CLI) and experiment-file save/create/delete.
- ``commands.py`` — the argv every job runs, and the selector a job targets.
- ``actor.py`` / ``errors.py`` / ``serialize.py`` — who acted, the typed
  expected failures, and the JSON-safe conversions.

**What this package may not do.** It never imports ``abkit.stats`` and never
imports ``abkit.cli``. A number reaches a door only through a named library
seam (``pipeline.readout``, ``reporting.builder``, ``planning``), and a
pipeline action only through an ``abk`` subprocess. It never takes the
pipeline lock. ``tests/control/`` gates all three, each with a hostile
fixture proving the gate bites.

**What may not import it.** The pipeline, ``abkit.stats`` and ``abkit.cli.main``
never import this package (subprocess isolation test). It needs no optional
extra: ``abk dashboard`` is a core command and routes through it. The MCP SDK
that APP-3 adds goes behind ``[serve]``, and only the doors that need it import
it.
"""

from abkit.control.actor import Actor
from abkit.control.errors import (
    BusyError,
    ConflictError,
    ControlError,
    ForbiddenError,
    InvalidRequestError,
    NotFoundError,
    NotReadyError,
    RateLimitedError,
    UnavailableError,
)
from abkit.control.project import (
    DASHBOARD_WORDING,
    GENERIC_WORDING,
    DbPool,
    DbSlot,
    DoorWording,
    ProjectHandle,
    load_project,
)
from abkit.control.registry import ProjectRegistry

__all__ = [
    "DASHBOARD_WORDING",
    "GENERIC_WORDING",
    "Actor",
    "BusyError",
    "ConflictError",
    "ControlError",
    "DbPool",
    "DbSlot",
    "DoorWording",
    "ForbiddenError",
    "InvalidRequestError",
    "NotFoundError",
    "NotReadyError",
    "ProjectHandle",
    "ProjectRegistry",
    "RateLimitedError",
    "UnavailableError",
    "load_project",
]

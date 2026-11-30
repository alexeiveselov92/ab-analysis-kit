"""JSON-safe conversions shared by the control layer's queries (m17 APP-1).

The contract every agent-facing query returns (APP-3 onward): a timestamp
crossing the boundary is an ISO-8601 UTC string, a number is a plain
``int``/``float`` or ``None`` — never a numpy scalar, never NaN. The dashboard
keeps its own ms-epoch vocabulary (its client reads ``_ms`` ints); both
helpers live here so neither door spells a conversion twice.

numpy is imported lazily: the hot plain-dict replies never touch it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ISO_FMT = "%Y-%m-%dT%H:%M:%SZ"


def json_default(o: Any) -> Any:
    """``json.dumps`` fallback for a numpy scalar or array; refuses the rest.

    ``overview.py`` scrubs its numbers through ``float()``, but a driver cell
    can still arrive as a numpy type inside a passthrough list (warnings,
    rationale).
    """
    import numpy as np

    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")


def ms_to_iso(ms: int | None) -> str | None:
    """An integer ms-epoch to an ISO-8601 UTC string (``None`` passes through).

    Millisecond precision is kept when present (``…T00:00:00.250Z``) and
    dropped when zero, so a whole-second cutoff reads the way it was written.
    """
    if ms is None:
        return None
    dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
    if dt.microsecond:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    return dt.strftime(_ISO_FMT)


def relative(path: Path, project_root: Path) -> str:
    """*path* as the root-relative posix string every reply speaks.

    A path outside the root keeps its own posix form rather than raising: a
    reply naming an odd location beats a 500 for a file the operator placed
    there.
    """
    try:
        return path.relative_to(project_root).as_posix()
    except ValueError:
        return path.as_posix()

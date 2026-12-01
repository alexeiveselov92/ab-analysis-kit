"""The local exploratory path (m17 D7, APP-7a).

Compute the team's method on a per-unit file, on the caller's machine:
``abk export`` (or the SQL the hosted ``get_unit_query`` returns) produces the
file and its sidecar; :func:`compare_file` and :func:`compare_segments` run the
pipeline's own per-pair code over it and return an :class:`ExploratoryResult`
— exploratory and not decision-valid by construction (D10).

Nothing here opens a warehouse connection or writes ``_ab_*``.
"""

from __future__ import annotations

from abkit.local.compare import (
    EXPLORATORY_NOTE,
    ExploratoryResult,
    PairResult,
    compare_file,
    compare_segments,
)
from abkit.local.errors import LocalError
from abkit.local.files import UnitFile, read_unit_file, write_unit_file
from abkit.local.settings import method_settings, settings_for
from abkit.local.sidecar import Sidecar, read_sidecar, sidecar_path

__all__ = [
    "EXPLORATORY_NOTE",
    "ExploratoryResult",
    "LocalError",
    "PairResult",
    "Sidecar",
    "UnitFile",
    "compare_file",
    "compare_segments",
    "method_settings",
    "read_sidecar",
    "read_unit_file",
    "settings_for",
    "sidecar_path",
    "write_unit_file",
]

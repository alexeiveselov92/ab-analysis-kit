"""The local MCP tools: ``abkit.local`` over files, for an agent (m17 APP-7b).

Served by the stdio ``abk mcp`` only — they read the CALLER's files and
compute on the caller's machine; the hosted server never computes a breakdown
(D7). Two rules make them safe to hand an agent:

- **Path scope** (review #26). Every path — the data file, its sidecar, a
  covariate file — must resolve, symlinks followed, inside ``--files-root``
  (default: the directory ``abk mcp`` started in). An agent cannot read an
  arbitrary file through them.
- **The team's method.** The computation is ``abkit.local.compare_file``,
  i.e. the pipeline's own per-pair code, never a test the agent writes, and
  every result is marked exploratory as fields (D10).

A ``LocalError`` is the caller's problem and becomes an ``InvalidRequestError``
carrying its message; anything else stays unexpected.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from abkit.control.errors import InvalidRequestError, NotFoundError
from abkit.control.serialize import to_jsonable

#: the most distinct values a segment split may have, unless raised per call
DEFAULT_MAX_SEGMENTS = 20
#: a hard ceiling on what a call may raise it to
MAX_SEGMENTS_CEILING = 200


def confine(root: Path, path: str | Path, what: str = "path") -> Path:
    """*path* resolved inside *root*, or a refusal that names neither outside path."""
    if not isinstance(path, str | Path) or not str(path).strip():
        raise InvalidRequestError(f"{what} must be a file path under the files root")
    base = root.resolve()
    candidate = Path(path)
    resolved = (candidate if candidate.is_absolute() else base / candidate).resolve()
    if not resolved.is_relative_to(base):
        raise InvalidRequestError(
            f"{what} is outside the files root — these tools read only under it "
            "(`abk mcp --files-root`)"
        )
    return resolved


def _confined_sidecar(root: Path, data: Path) -> None:
    from abkit.local.sidecar import sidecar_path

    side = sidecar_path(data)
    if side.exists() or side.is_symlink():
        confine(root, side, "the file's sidecar")


def _local_errors() -> Any:
    from contextlib import contextmanager

    from abkit.local import LocalError

    @contextmanager
    def mapping() -> Any:
        try:
            yield
        except LocalError as exc:
            raise InvalidRequestError(str(exc)) from exc

    return mapping()


def get_file_info(root: Path, path: str) -> dict[str, Any]:
    """Columns, row count, arms, empty cells per column, and the sidecar."""
    from abkit.local import read_sidecar, read_unit_file
    from abkit.local.sidecar import sidecar_path

    data = confine(root, path)
    if not data.is_file():
        raise NotFoundError(f"no such file under the files root: {path}")
    _confined_sidecar(root, data)
    with _local_errors():
        unit_file = read_unit_file(data)
        sidecar = read_sidecar(data) if sidecar_path(data).is_file() else None
    names = sidecar.columns if sidecar is not None else {}
    variant_column = names.get("variant", "variant")
    arms: dict[str, int] | None = None
    if variant_column in unit_file.columns:
        arms = {}
        for arm in unit_file.columns[variant_column]:
            arms[str(arm)] = arms.get(str(arm), 0) + 1
    empty = {
        name: sum(1 for v in values if v is None or v == "")
        for name, values in unit_file.columns.items()
    }
    return to_jsonable(
        {
            "path": str(data.relative_to(root.resolve())),
            "rows": unit_file.row_count,
            "columns": list(unit_file.columns),
            "arms": arms,
            "empty_cells": {k: v for k, v in empty.items() if v},
            "sidecar": sidecar.to_dict() if sidecar is not None else None,
        }
    )


def _common(root: Path, path: str, covariate_file: str | None) -> tuple[Path, Path | None]:
    data = confine(root, path)
    if not data.is_file():
        raise NotFoundError(f"no such file under the files root: {path}")
    _confined_sidecar(root, data)
    covariate = None
    if covariate_file is not None:
        covariate = confine(root, covariate_file, "covariate_file")
        if not covariate.is_file():
            raise NotFoundError(f"no such file under the files root: {covariate_file}")
    return data, covariate


def query_file_comparison(
    root: Path,
    path: str,
    *,
    settings: dict[str, Any] | None = None,
    signature: str | None = None,
    columns: dict[str, str] | None = None,
    stratum_type: str | None = None,
    covariate_file: str | None = None,
) -> dict[str, Any]:
    """``abkit.local.compare_file`` over one file under the files root."""
    from abkit.local import compare_file

    data, covariate = _common(root, path, covariate_file)
    with _local_errors():
        result = compare_file(
            data,
            settings,
            signature=signature,
            columns=columns,
            stratum_type=stratum_type,
            covariate_file=covariate,
        )
    return to_jsonable(result.to_dict())


def query_file_segments(
    root: Path,
    path: str,
    column: str,
    *,
    settings: dict[str, Any] | None = None,
    signature: str | None = None,
    columns: dict[str, str] | None = None,
    stratum_type: str | None = None,
    covariate_file: str | None = None,
    max_segments: int = DEFAULT_MAX_SEGMENTS,
) -> dict[str, Any]:
    """``abkit.local.compare_segments``: one exploratory result per value."""
    from abkit.local import compare_segments

    if isinstance(max_segments, bool) or not isinstance(max_segments, int):
        raise InvalidRequestError("max_segments must be an integer")
    if not 1 <= max_segments <= MAX_SEGMENTS_CEILING:
        raise InvalidRequestError(f"max_segments must be between 1 and {MAX_SEGMENTS_CEILING}")
    data, covariate = _common(root, path, covariate_file)
    with _local_errors():
        results = compare_segments(
            data,
            settings,
            column=column,
            signature=signature,
            columns=columns,
            stratum_type=stratum_type,
            covariate_file=covariate,
            max_segments=max_segments,
        )
    return to_jsonable(
        {
            "column": column,
            "segments": [r.to_dict() for r in results],
            "note": (
                "Each segment is exploratory and uncorrected: with many segments some "
                "will look significant by chance alone. Not a decision."
            ),
        }
    )


__all__ = [
    "DEFAULT_MAX_SEGMENTS",
    "MAX_SEGMENTS_CEILING",
    "confine",
    "get_file_info",
    "query_file_comparison",
    "query_file_segments",
]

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
#: an agent's call must not be able to exhaust the machine's memory: a CSV is
#: held as Python strings (several times its size), a Parquet file can expand
#: many times on read — so both are bounded before they are opened
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_ROWS = 20_000_000
#: how many distinct arms get_file_info lists (a wrong column is not an oracle)
MAX_LISTED_ARMS = 50


def confine(root: Path, path: str | Path, what: str = "path") -> Path:
    """*path* resolved inside *root*, or a refusal that names neither outside path."""
    if not isinstance(path, str | Path) or not str(path).strip():
        raise InvalidRequestError(f"{what} must be a file path under the files root")
    base = root.resolve()
    try:
        candidate = Path(path)
        resolved = (candidate if candidate.is_absolute() else base / candidate).resolve()
    except (OSError, RuntimeError, ValueError) as exc:  # a loop, a NUL byte, …
        raise InvalidRequestError(f"{what} cannot be resolved ({type(exc).__name__})") from exc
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


def _bounded(path: Path) -> None:
    """Refuse a file too large to read safely, before reading it."""
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise InvalidRequestError(
            f"{path.name} is {size // (1024 * 1024)} MB, over this tool's "
            f"{MAX_FILE_BYTES // (1024 * 1024)} MB — use abkit.local from Python instead"
        )
    if path.suffix.lower() == ".parquet":
        try:
            import pyarrow.parquet as pq  # type: ignore[import-untyped]  # noqa: PLC0415

            metadata = pq.ParquetFile(path).metadata
        except ImportError:
            return  # read_unit_file names the missing extra
        except Exception as exc:  # noqa: BLE001 - a malformed file is the caller's
            raise InvalidRequestError(f"{path.name}: not a readable Parquet file") from exc
        if metadata.num_rows > MAX_ROWS:
            raise InvalidRequestError(
                f"{path.name} has {metadata.num_rows} rows, over this tool's {MAX_ROWS}"
            )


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
    _bounded(data)
    with _local_errors():
        unit_file = read_unit_file(data)
        sidecar = read_sidecar(data) if sidecar_path(data).is_file() else None
    names = sidecar.columns if sidecar is not None else {}
    variant_column = names.get("variant", "variant")
    arms: dict[str, int] | None = None
    distinct_arms = None
    if variant_column in unit_file.columns:
        counts: dict[str, int] = {}
        for arm in unit_file.columns[variant_column]:
            counts[str(arm)] = counts.get(str(arm), 0) + 1
        distinct_arms = len(counts)
        arms = dict(sorted(counts.items())[:MAX_LISTED_ARMS])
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
            "distinct_arms": distinct_arms,
            "empty_cells": {k: v for k, v in empty.items() if v},
            "sidecar": sidecar.to_dict() if sidecar is not None else None,
        }
    )


def _common(
    root: Path, path: str, covariate_file: str | None, sidecar: str | None
) -> tuple[Path, Path | None, Path | None]:
    data = confine(root, path)
    if not data.is_file():
        raise NotFoundError(f"no such file under the files root: {path}")
    _confined_sidecar(root, data)
    _bounded(data)
    covariate = None
    if covariate_file is not None:
        covariate = confine(root, covariate_file, "covariate_file")
        if not covariate.is_file():
            raise NotFoundError(f"no such file under the files root: {covariate_file}")
        _bounded(covariate)
    side = None
    if sidecar is not None:
        # another file's sidecar — e.g. the export's, for a copy with a column
        # joined on (the copy has no sidecar of its own by name)
        side = confine(root, sidecar, "sidecar")
        if not side.is_file():
            raise NotFoundError(f"no such file under the files root: {sidecar}")
    return data, covariate, side


def query_file_comparison(
    root: Path,
    path: str,
    *,
    settings: dict[str, Any] | None = None,
    signature: str | None = None,
    columns: dict[str, str] | None = None,
    stratum_type: str | None = None,
    covariate_file: str | None = None,
    sidecar: str | None = None,
) -> dict[str, Any]:
    """``abkit.local.compare_file`` over one file under the files root."""
    from abkit.local import compare_file

    data, covariate, side = _common(root, path, covariate_file, sidecar)
    with _local_errors():
        result = compare_file(
            data,
            settings,
            signature=signature,
            columns=columns,
            stratum_type=stratum_type,
            covariate_file=covariate,
            sidecar=side,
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
    sidecar: str | None = None,
    max_segments: int = DEFAULT_MAX_SEGMENTS,
) -> dict[str, Any]:
    """``abkit.local.compare_segments``: one exploratory result per value."""
    from abkit.local import compare_segments

    if isinstance(max_segments, bool) or not isinstance(max_segments, int):
        raise InvalidRequestError("max_segments must be an integer")
    if not 1 <= max_segments <= MAX_SEGMENTS_CEILING:
        raise InvalidRequestError(f"max_segments must be between 1 and {MAX_SEGMENTS_CEILING}")
    data, covariate, side = _common(root, path, covariate_file, sidecar)
    with _local_errors():
        results = compare_segments(
            data,
            settings,
            column=column,
            signature=signature,
            columns=columns,
            stratum_type=stratum_type,
            covariate_file=covariate,
            sidecar=side,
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

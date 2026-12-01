"""Per-unit files — the local path's input (m17 D7, APP-7a).

One row per unit: the unit key, its arm, the metric's role columns, and
optionally the CUPED covariate (already joined, absent → 0.0) and the stratum.
CSV is always available (stdlib); Parquet needs the optional ``[parquet]``
extra (pyarrow), imported only when a ``.parquet`` path is touched.

Two encoding rules carry the parity claim, so they are not style:

- floats are written with ``repr`` — the shortest string that round-trips to
  the SAME double, so a CSV costs no ULP on the way through;
- unit keys are written as ``str(unit)``, which is the form ``load_metric``
  keys and SORTS them by. The bootstrap replicates index the per-arm arrays in
  that order, so a different key form is a different draw.

A stratum keeps its TYPE through the sidecar (``stratum_type``): the stats core
groups strata with ``np.unique``, which sorts, and ``"10" < "9"`` while
``10 > 9`` — a CSV that turned integer strata into strings would reorder them.
"""

from __future__ import annotations

import csv
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from abkit.loaders.metric_loader import MetricLoadResult
from abkit.local.errors import LocalError

#: the canonical column names ``abk export`` writes, in this order
UNIT = "unit"
VARIANT = "variant"
COVARIATE = "covariate"
STRATUM = "stratum"

#: the role columns each metric type needs (beyond unit/variant)
ROLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "sample": ("value",),
    "fraction": ("count", "nobs"),
    "ratio": ("numerator", "denominator"),
}

#: the stratum types a file can carry faithfully
STRATUM_TYPES = ("int", "float", "str", "bool")

SUFFIXES = (".csv", ".parquet")


@dataclass(frozen=True)
class UnitFile:
    """A per-unit file, read: column name → values in file order."""

    path: Path
    columns: dict[str, list[Any]]

    @property
    def row_count(self) -> int:
        return len(next(iter(self.columns.values()), []))

    def column(self, name: str) -> list[Any]:
        if name not in self.columns:
            raise LocalError(
                f"{self.path.name}: no column {name!r} (have: {', '.join(self.columns)})"
            )
        return self.columns[name]

    def subset(self, keep: Sequence[bool]) -> UnitFile:
        """The same file restricted to the rows where *keep* is true."""
        return UnitFile(
            path=self.path,
            columns={
                name: [v for v, k in zip(values, keep, strict=True) if k]
                for name, values in self.columns.items()
            },
        )


def _check_suffix(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise LocalError(
            f"{path.name}: unsupported file type {suffix or '(none)'!r} — "
            "use .csv, or .parquet with the [parquet] extra"
        )
    return suffix


def _pyarrow() -> Any:
    try:
        import pyarrow  # type: ignore[import-untyped]  # noqa: PLC0415 - optional extra
        import pyarrow.parquet  # type: ignore[import-untyped]  # noqa: F401, PLC0415
    except ImportError as exc:
        raise LocalError(
            "Parquet needs the optional extra: pip install 'ab-analysis-kit[parquet]' "
            "(or use a .csv file)"
        ) from exc
    return pyarrow


def read_unit_file(path: str | Path) -> UnitFile:
    """Read a per-unit CSV or Parquet file. CSV cells stay strings."""
    path = Path(path)
    suffix = _check_suffix(path)
    if not path.is_file():
        raise LocalError(f"{path}: no such file")
    if suffix == ".parquet":
        pa = _pyarrow()
        table = pa.parquet.read_table(path)
        return UnitFile(
            path=path, columns={n: table.column(n).to_pylist() for n in table.column_names}
        )
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise LocalError(f"{path.name}: the file is empty (no header row)") from exc
        if len(set(header)) != len(header):
            raise LocalError(f"{path.name}: duplicate column names in the header")
        columns: dict[str, list[Any]] = {name: [] for name in header}
        for line_no, row in enumerate(reader, start=2):
            if len(row) != len(header):
                raise LocalError(
                    f"{path.name}: line {line_no} has {len(row)} fields, the header {len(header)}"
                )
            for name, cell in zip(header, row, strict=True):
                columns[name].append(cell)
    return UnitFile(path=path, columns=columns)


def _float(value: Any, column: str, path: Path, row: int) -> float:
    if value is None or value == "":
        return math.nan
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise LocalError(
            f"{path.name}: column {column!r} row {row} is not a number: {value!r}"
        ) from exc


def _stratum_value(value: Any, stratum_type: str) -> Any:
    if isinstance(value, str):
        if stratum_type == "int":
            return int(value)
        if stratum_type == "float":
            return float(value)
        if stratum_type == "bool":
            if value not in ("True", "False"):
                raise ValueError(value)
            return value == "True"
    return value


def stratum_type_of(values: Iterable[Any]) -> str:
    """The one type a stratum column carries, or a refusal naming the problem."""
    kinds = set()
    for value in values:
        if value is None:
            raise LocalError("the stratum column has a NULL — the pipeline cannot group it either")
        if isinstance(value, bool):
            kinds.add("bool")
        elif isinstance(value, int | np.integer):
            kinds.add("int")
        elif isinstance(value, float | np.floating):
            kinds.add("float")
        elif isinstance(value, str):
            kinds.add("str")
        else:
            raise LocalError(
                f"stratum value {value!r} is a {type(value).__name__}; a file carries "
                f"only {', '.join(STRATUM_TYPES)} strata faithfully"
            )
    if not kinds:
        return "str"
    if kinds == {"int", "float"}:
        return "float"
    if len(kinds) > 1:
        raise LocalError(f"the stratum column mixes types ({', '.join(sorted(kinds))})")
    return kinds.pop()


def to_loaded(
    unit_file: UnitFile,
    *,
    metric: str,
    metric_type: str,
    variants: Sequence[str],
    columns: Mapping[str, str] | None = None,
    with_covariate: bool = False,
    with_stratum: bool = False,
    stratum_type: str = "str",
) -> MetricLoadResult:
    """A file → the pipeline's ``MetricLoadResult``, in the pipeline's unit order.

    Holds the file to ``load_metric``'s contract: one row per unit within an
    arm, every arm declared. *columns* maps a canonical name (``unit``,
    ``variant``, a role, ``covariate``, ``stratum``) to the file's column, for a
    file that does not use the canonical names.
    """
    if metric_type not in ROLE_COLUMNS:
        raise LocalError(f"unknown metric type {metric_type!r}")
    names = dict(columns or {})

    def col(canonical: str) -> list[Any]:
        return unit_file.column(names.get(canonical, canonical))

    roles = list(ROLE_COLUMNS[metric_type])
    if with_covariate:
        roles.append(COVARIATE)
    units = [str(u) for u in col(UNIT)]
    arms = [str(v) for v in col(VARIANT)]
    role_values = {role: col(role) for role in roles}
    strata = col(STRATUM) if with_stratum else None
    if with_stratum and stratum_type not in STRATUM_TYPES:
        raise LocalError(f"stratum_type must be one of {', '.join(STRATUM_TYPES)}")

    declared = set(variants)
    by_arm: dict[str, list[int]] = {}
    for i, arm in enumerate(arms):
        if arm not in declared:
            raise LocalError(
                f"{unit_file.path.name}: row {i + 2} has arm {arm!r}, not one of "
                f"the declared {', '.join(variants)}"
            )
        by_arm.setdefault(arm, []).append(i)

    units_by_variant: dict[str, np.ndarray] = {}
    roles_by_variant: dict[str, dict[str, np.ndarray]] = {}
    strata_by_variant: dict[str, np.ndarray | None] = {}
    for arm, rows in by_arm.items():
        # load_metric's canonical order: sorted by the str() unit key
        rows = sorted(rows, key=units.__getitem__)
        keys = [units[i] for i in rows]
        if len(set(keys)) != len(keys):
            raise LocalError(
                f"{unit_file.path.name}: arm {arm!r} has duplicate units — the "
                "contract is one row per unit"
            )
        units_by_variant[arm] = np.array(keys, dtype=object)
        roles_by_variant[arm] = {
            role: np.array(
                [_float(values[i], role, unit_file.path, i + 2) for i in rows], dtype=np.float64
            )
            for role, values in role_values.items()
        }
        if strata is None:
            strata_by_variant[arm] = None
        else:
            try:
                cast = [_stratum_value(strata[i], stratum_type) for i in rows]
            except ValueError as exc:
                raise LocalError(
                    f"{unit_file.path.name}: a stratum value is not a {stratum_type}: {exc}"
                ) from exc
            strata_by_variant[arm] = np.array(cast, dtype=object)
    return MetricLoadResult(
        metric=metric,
        units_by_variant=units_by_variant,
        roles_by_variant=roles_by_variant,
        strata_by_variant=strata_by_variant,
    )


def write_unit_file(
    path: str | Path,
    loaded: MetricLoadResult,
    *,
    metric_type: str,
    variants: Sequence[str],
) -> dict[str, Any]:
    """Write a load as a canonical per-unit file; return what the sidecar records.

    Arms are written in *variants* order, units within an arm in the load's
    (already canonical) order. The covariate is written when the load carries
    one, the stratum when the load has strata.
    """
    path = Path(path)
    suffix = _check_suffix(path)
    roles = list(ROLE_COLUMNS[metric_type])
    arms = [v for v in variants if v in loaded.units_by_variant]
    with_covariate = any(COVARIATE in loaded.roles_by_variant.get(v, {}) for v in arms)
    with_stratum = any(loaded.strata_by_variant.get(v) is not None for v in arms)
    if with_covariate:
        roles.append(COVARIATE)
    header = [UNIT, VARIANT, *roles] + ([STRATUM] if with_stratum else [])

    strata_values = [
        s
        for v in arms
        if (arm_strata := loaded.strata_by_variant.get(v)) is not None
        for s in arm_strata
    ]
    stratum_type = stratum_type_of(strata_values) if with_stratum else None

    rows: list[list[Any]] = []
    for arm in arms:
        units = loaded.units_by_variant[arm]
        arm_roles = loaded.roles_by_variant[arm]
        strata = loaded.strata_by_variant.get(arm)
        for i, unit in enumerate(units):
            row: list[Any] = [str(unit), arm, *(float(arm_roles[r][i]) for r in roles)]
            if with_stratum:
                assert strata is not None
                value = strata[i]
                row.append(value.item() if isinstance(value, np.generic) else value)
            rows.append(row)

    if suffix == ".parquet":
        pa = _pyarrow()
        table = pa.table({name: [r[j] for r in rows] for j, name in enumerate(header)})
        pa.parquet.write_table(table, path)
    else:
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(header)
            for row in rows:
                writer.writerow(
                    [repr(cell) if isinstance(cell, float) else str(cell) for cell in row]
                )
    return {
        "rows": len(rows),
        "columns": header,
        "covariate_joined": with_covariate,
        "stratum_column": STRATUM if with_stratum else None,
        "stratum_type": stratum_type,
    }


__all__ = [
    "COVARIATE",
    "ROLE_COLUMNS",
    "STRATUM",
    "STRATUM_TYPES",
    "UNIT",
    "VARIANT",
    "UnitFile",
    "read_unit_file",
    "stratum_type_of",
    "to_loaded",
    "write_unit_file",
]

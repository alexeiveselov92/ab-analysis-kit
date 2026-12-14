"""In-memory :class:`BaseDatabaseManager` for unit tests.

Behaves like the SQL backends (enforced primary key, LWW version upserts,
honest atomic lock claim) and evaluates the small SQL dialect the
internal-tables mixins actually emit — SELECT with optional DISTINCT,
aggregates (count/min/max/sum), WHERE equality/range predicates, GROUP BY and
ORDER BY. Anything outside that dialect raises, so a mixin quietly drifting
into unsupported SQL fails loudly here.

Also the fixture backend for the pipeline-level tests (idempotent re-run,
planner anti-join) in later work packages.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from abkit.core.models import ColumnDefinition, TableModel
from abkit.database.manager import BaseDatabaseManager
from abkit.utils.datetime_utils import now_utc_naive

_WHERE_RE = re.compile(
    r"^(\w+)\s*(=|<>|>=|<=|>|<)\s*(%\((\w+)\)s|'([^']*)')$",
)
_SELECT_RE = re.compile(
    r"^SELECT\s+(DISTINCT\s+)?(?P<items>.+?)\s+FROM\s+(?P<table>\S+?)(?P<final>\s+FINAL)?"
    r"(?:\s+WHERE\s+(?P<where>.+?))?"
    r"(?:\s+GROUP\s+BY\s+(?P<group>.+?))?"
    r"(?:\s+ORDER\s+BY\s+(?P<order>.+?))?"
    r"(?:\s+LIMIT\s+(?P<limit>\S+))?$",
    re.IGNORECASE,
)
_ITEM_RE = re.compile(
    r"^(?:(?P<func>\w+)\((?P<arg>\*|\w+)\)|(?P<col>\w+))(?:\s+AS\s+(?P<alias>\w+))?$", re.IGNORECASE
)


#: the m8 WP5 incremental-copy batch bounds, as injected through
#: ``{{ ab_added_filters }}``: ``col >= 'ts' AND col < 'ts'``
_BATCH_BOUNDS_RE = re.compile(
    r"(\w+) >= '(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})' "
    r"AND \1 < '(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})'"
)


def serve_assignment_pushdown(project, normalized_query: str, raw_rows: list[dict]) -> list[dict]:
    """Evaluate the WP2 exposure pushdown over scripted assignment rows.

    Fake managers that serve assignment SQL by returning raw scripted rows (they
    do not parse the ``FROM (<subquery>)`` wrapper) route through here so the
    ``LIMIT 1`` column probe and the ``GROUP BY`` MIN/COUNT aggregation share the
    ONE fake-DB implementation (``manager._project``) with the real SQL evaluator.

    - the WP5 batch bounds (``col >= 'ts' AND col < 'ts'``, injected through
      ``{{ ab_added_filters }}``) are applied FIRST, with real-backend
      semantics: a bound on a column the scripted rows do not carry raises the
      unknown-column error ClickHouse/PG/MySQL would raise.
    - ``SELECT * ... LIMIT 1`` (no ``GROUP BY``) → the first raw row verbatim, so
      the missing-column check sees the source's ACTUAL columns.
    - the aggregation → ``project`` (the manager's own ``_project``) over the
      parsed select-list + ``GROUP BY`` columns.
    """
    rows = [dict(r) for r in raw_rows]
    bounds = _BATCH_BOUNDS_RE.search(normalized_query)
    if bounds:
        col = bounds.group(1)
        lo = datetime.strptime(bounds.group(2), "%Y-%m-%d %H:%M:%S")
        hi = datetime.strptime(bounds.group(3), "%Y-%m-%d %H:%M:%S")
        if any(col not in r for r in rows):
            raise ValueError(
                f"unknown column '{col}' in the assignment source "
                "(the fake mirrors a real backend's unknown-column error)"
            )
        rows = [r for r in rows if lo <= r[col] < hi]
    if "GROUP BY" not in normalized_query.upper():
        return rows[:1]
    items = normalized_query.split(" FROM (", 1)[0][len("SELECT ") :]
    items_raw = [i.strip() for i in items.split(",")]
    group_cols = [c.strip() for c in normalized_query.split(" GROUP BY ", 1)[1].split(",")]
    return project(rows, items_raw, False, group_cols)


def _coerce(value: Any) -> Any:
    """numpy → plain Python, NaN → None (mirrors the real managers)."""
    if value is None:
        return None
    if isinstance(value, np.datetime64):
        if np.isnat(value):
            return None
        seconds = (value - np.datetime64("1970-01-01T00:00:00")) / np.timedelta64(1, "s")
        return datetime.fromtimestamp(float(seconds), tz=timezone.utc).replace(tzinfo=None)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        f = float(value)
        return None if math.isnan(f) else f
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


class FakeDatabaseManager(BaseDatabaseManager):
    """Dict-backed manager with SQL-backend semantics."""

    def __init__(
        self,
        internal_location: str = "abkit_internal",
        data_location: str = "analytics",
        clickhouse_like: bool = False,
    ) -> None:
        self._internal = internal_location
        self._data = data_location
        self._clickhouse_like = clickhouse_like
        self._rows: dict[str, list[dict[str, Any]]] = {}
        self._models: dict[str, TableModel] = {}  # bare name -> model
        # live schema, distinct from _models: register_table overwrites the
        # model with the CURRENT code's shape on every ensure_tables, while
        # the live column list only grows through create_table/_add_column —
        # exactly the split the ensure_columns migration diffs against.
        self._columns: dict[str, list[str]] = {}  # bare name -> live columns
        self.queries: list[tuple[str, dict | None]] = []  # every execute_query call
        self.closed = False

    # ── helpers ──────────────────────────────────────────────────────────────

    @staticmethod
    def _bare(table_name: str) -> str:
        return table_name.split(".")[-1]

    def _store(self, table_name: str) -> list[dict[str, Any]]:
        return self._rows.setdefault(self._bare(table_name), [])

    def _model(self, table_name: str) -> TableModel | None:
        return self._models.get(self._bare(table_name))

    def _parse_where(
        self, where_clause: str, params: dict[str, Any] | None
    ) -> list[tuple[str, str, Any]]:
        conditions: list[tuple[str, str, Any]] = []
        for raw in re.split(r"\s+AND\s+", where_clause.strip(), flags=re.IGNORECASE):
            match = _WHERE_RE.match(raw.strip())
            if not match:
                raise ValueError(f"FakeDatabaseManager cannot parse predicate: {raw!r}")
            col, op, _, param_name, literal = match.groups()
            value = literal if param_name is None else (params or {})[param_name]
            conditions.append((col, op, value))
        return conditions

    @staticmethod
    def _matches(row: dict[str, Any], conditions: list[tuple[str, str, Any]]) -> bool:
        for col, op, value in conditions:
            have = row.get(col)
            if op == "=":
                ok = have == value
            elif op == "<>":
                ok = have != value
            elif have is None or value is None:
                ok = False
            elif op == ">=":
                ok = have >= value
            elif op == "<=":
                ok = have <= value
            elif op == ">":
                ok = have > value
            else:
                ok = have < value
            if not ok:
                return False
        return True

    # ── ABC implementation ───────────────────────────────────────────────────

    def execute_query(
        self, query: str, params: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        self.queries.append((query, params))
        normalized = " ".join(query.split())
        if not normalized.upper().startswith("SELECT"):
            raise ValueError(f"FakeDatabaseManager only evaluates SELECT, got: {normalized!r}")
        match = _SELECT_RE.match(normalized)
        if not match:
            raise ValueError(f"FakeDatabaseManager cannot parse query: {normalized!r}")

        distinct = bool(match.group(1))
        table_bare = self._bare(match.group("table"))
        rows = [dict(r) for r in self._rows.get(table_bare, [])]
        model = self._models.get(table_bare)
        if self._clickhouse_like and model is not None and model.version_column:
            if match.group("final"):
                collapsed: dict[tuple, dict] = {}
                for r in rows:
                    key = tuple(repr(r.get(c)) for c in model.primary_key)
                    held = collapsed.get(key)
                    if held is None or (
                        r.get(model.version_column) is not None
                        and (
                            held.get(model.version_column) is None
                            or r[model.version_column] >= held[model.version_column]
                        )
                    ):
                        collapsed[key] = r
                rows = list(collapsed.values())
            else:
                keys = [tuple(repr(r.get(c)) for c in model.primary_key) for r in rows]
                if len(keys) != len(set(keys)):
                    raise AssertionError(
                        f"non-FINAL read of versioned table {table_bare} saw "
                        "duplicate primary keys — a correctness-sensitive read "
                        "is missing its dedup (quorum 'correctness under async merge')"
                    )
        if match.group("where"):
            conditions = self._parse_where(match.group("where"), params)
            rows = [r for r in rows if self._matches(r, conditions)]

        items_raw = [i.strip() for i in match.group("items").split(",")]
        group_cols = (
            [c.strip() for c in match.group("group").split(",")] if match.group("group") else None
        )

        result = self._project(rows, items_raw, distinct, group_cols)

        if match.group("order"):
            for spec in reversed([s.strip() for s in match.group("order").split(",")]):
                parts = spec.split()
                col = parts[0]
                desc = len(parts) > 1 and parts[1].upper() == "DESC"
                result.sort(key=lambda r: (r.get(col) is None, r.get(col)), reverse=desc)
        if match.group("limit"):
            limit_raw = match.group("limit")
            limit = (
                (params or {}).get(limit_raw[2:-2])
                if limit_raw.startswith("%(")
                else int(limit_raw)
            )
            result = result[: int(limit)]
        # m9 WP5 cost accounting: the fake mirrors a SQL backend — it can
        # honestly report rows RETURNED and wall-time, never engine scans
        # (so `scan_stats` stays False and a report prints n/a, exactly like
        # PostgreSQL/MySQL).
        self._record_query(len(result), 0.0)
        return result

    def _project(
        self,
        rows: list[dict[str, Any]],
        items_raw: list[str],
        distinct: bool,
        group_cols: list[str] | None,
    ) -> list[dict[str, Any]]:
        items = []
        for raw in items_raw:
            if raw == "*":
                items.append(("*", None, None))
                continue
            m = _ITEM_RE.match(raw)
            if not m:
                raise ValueError(f"FakeDatabaseManager cannot parse select item: {raw!r}")
            if m.group("func"):
                items.append((m.group("func").lower(), m.group("arg"), m.group("alias")))
            else:
                items.append(("col", m.group("col"), m.group("alias") or m.group("col")))

        has_aggregate = any(f not in ("*", "col") for f, _, _ in items)

        if items == [("*", None, None)]:
            projected = [dict(r) for r in rows]
        elif has_aggregate:
            groups: dict[tuple, list[dict]] = {}
            if group_cols:
                for r in rows:
                    groups.setdefault(tuple(r.get(c) for c in group_cols), []).append(r)
            else:
                groups[()] = rows
            projected = []
            for key, grouped in groups.items():
                out: dict[str, Any] = {}
                if group_cols:
                    out.update(dict(zip(group_cols, key, strict=True)))
                for func, arg, alias in items:
                    if func == "col":
                        if group_cols is None or arg not in group_cols:
                            raise ValueError(f"non-grouped bare column {arg!r} with aggregates")
                        continue
                    name = alias or f"{func}({arg})"
                    values = (
                        [r.get(arg) for r in grouped if r.get(arg) is not None]
                        if arg != "*"
                        else grouped
                    )
                    if func == "count":
                        out[name] = len(grouped) if arg == "*" else len(values)
                    elif func == "min":
                        out[name] = min(values) if values else None
                    elif func == "max":
                        out[name] = max(values) if values else None
                    elif func == "sum":
                        out[name] = sum(values) if values else None
                    else:
                        raise ValueError(f"unsupported aggregate: {func}")
                projected.append(out)
        else:
            projected = [
                {alias: r.get(col) for kind, col, alias in items if kind == "col"} for r in rows
            ]

        if distinct:
            seen = set()
            unique = []
            for r in projected:
                key = tuple(sorted((k, repr(v)) for k, v in r.items()))
                if key not in seen:
                    seen.add(key)
                    unique.append(r)
            projected = unique
        return projected

    def create_table(
        self, table_name: str, table_model: TableModel, if_not_exists: bool = True
    ) -> None:
        bare = self._bare(table_name)
        if bare in self._models and not if_not_exists:
            raise ValueError(f"table exists: {table_name}")
        self._models[bare] = table_model
        self._columns[bare] = [col.name for col in table_model.columns]
        self._rows.setdefault(bare, [])

    def register_table(self, table_name: str, table_model: TableModel) -> None:
        self._models[self._bare(table_name)] = table_model

    def table_exists(self, table_name: str, schema: str | None = None) -> bool:
        return self._bare(table_name) in self._rows

    def list_columns(self, table_name: str, schema: str | None = None) -> list[str]:
        bare = self._bare(table_name)
        if bare in self._columns:
            return list(self._columns[bare])
        # Tables seeded without create_table (scripted helpers): fall back to
        # the registered model, i.e. live == model, so ensure_columns no-ops.
        model = self._models.get(bare)
        return [col.name for col in model.columns] if model else []

    def _add_column(self, table_name: str, column: ColumnDefinition) -> None:
        bare = self._bare(table_name)
        self._columns.setdefault(bare, []).append(column.name)
        # SQL semantics: existing rows read the new column back as NULL — or as
        # the DEFAULT when the addition declares one, which is the only shape
        # `ensure_columns` accepts for a NOT-NULL column (m13 STAT-6).
        for row in self._rows.get(bare, []):
            row.setdefault(column.name, column.default)

    def insert_batch(
        self, table_name: str, data: dict[str, np.ndarray], conflict_strategy: str = "ignore"
    ) -> int:
        if not data:
            return 0
        lengths = {len(arr) for arr in data.values()}
        if len(lengths) > 1:
            raise ValueError("All arrays must have same length")
        num_rows = lengths.pop()
        model = self._model(table_name)
        store = self._store(table_name)
        pk = model.primary_key if model else []
        version_col = model.version_column if model else None

        # A per-call primary-key index: the LWW upsert below used to scan the
        # whole store for every inserted row, which is O(rows²) per table and
        # made one scaffolded `abk run` cost ~11 s of pure fixture time once
        # the M9 STATE stage started writing 600 units × 14 days. Built fresh
        # per call (and discarded after), so there is no cross-call cache to
        # keep in sync with delete_rows/execute_query.
        index: dict[tuple, dict] = {}
        if pk and not (self._clickhouse_like and version_col is not None):
            for existing_row in store:
                index[tuple(existing_row.get(c) for c in pk)] = existing_row

        inserted = 0
        for i in range(num_rows):
            row = {col: _coerce(data[col][i]) for col in data}
            if self._clickhouse_like and version_col is not None:
                # ReplacingMergeTree semantics: duplicates coexist until a
                # merge; only FINAL reads collapse them (see execute_query).
                store.append(row)
                inserted += 1
                continue
            if pk:
                key = tuple(row.get(c) for c in pk)
                existing = index.get(key)
                if existing is not None:
                    if conflict_strategy == "fail":
                        raise ValueError(f"duplicate primary key: {key}")
                    if conflict_strategy == "replace" or (
                        version_col is not None
                        and row.get(version_col) is not None
                        and (
                            existing.get(version_col) is None
                            or row[version_col] >= existing[version_col]
                        )
                    ):
                        existing.clear()
                        existing.update(row)
                    inserted += 1
                    continue
                index[key] = row  # a later row in THIS batch must find it too
            store.append(row)
            inserted += 1
        return inserted

    def get_max_timestamp(
        self,
        table_name: str,
        where_clause: str = "",
        params: dict[str, Any] | None = None,
        timestamp_column: str = "timestamp",
    ) -> datetime | None:
        rows = self._store(table_name)
        if where_clause:
            conditions = self._parse_where(where_clause, params)
            rows = [r for r in rows if self._matches(r, conditions)]
        values = [r.get(timestamp_column) for r in rows if r.get(timestamp_column) is not None]
        return max(values) if values else None

    def try_acquire_lock(
        self,
        table_name: str,
        key_columns: dict[str, Any],
        row: dict[str, Any],
        *,
        status_column: str = "status",
        running_value: str = "running",
        heartbeat_column: str = "started_at",
        timeout_seconds: int = 3600,
        token_column: str | None = None,
    ) -> bool:
        for key, value in key_columns.items():
            if row.get(key) != value:
                raise ValueError(f"lock row value for {key!r} != key_columns value")
        store = self._store(table_name)
        stale_before = now_utc_naive() - timedelta(seconds=timeout_seconds)
        matching = [r for r in store if all(r.get(k) == v for k, v in key_columns.items())]
        for r in matching:
            heartbeat = r.get(heartbeat_column)
            if (
                r.get(status_column) == running_value
                and heartbeat is not None
                and heartbeat >= stale_before
            ):
                return False
        for r in matching:
            store.remove(r)
        store.append({k: _coerce(v) for k, v in row.items()})
        return True

    def upsert_record(
        self,
        table_name: str,
        key_columns: dict[str, Any],
        data: dict[str, np.ndarray],
        sync: bool = False,
    ) -> int:
        store = self._store(table_name)
        store[:] = [r for r in store if not all(r.get(k) == v for k, v in key_columns.items())]
        return self.insert_batch(table_name, data, conflict_strategy="fail")

    def delete_rows(
        self,
        table_name: str,
        where_clause: str,
        params: dict[str, Any] | None = None,
        sync: bool = False,
    ) -> int:
        store = self._store(table_name)
        conditions = self._parse_where(where_clause, params)
        keep = [r for r in store if not self._matches(r, conditions)]
        deleted = len(store) - len(keep)
        store[:] = keep
        return deleted

    @property
    def final_modifier(self) -> str:
        return " FINAL" if self._clickhouse_like else ""

    @property
    def internal_location(self) -> str:
        return self._internal

    @property
    def data_location(self) -> str:
        return self._data

    def close(self) -> None:
        self.closed = True


# ── the plan's warehouse-side aggregate (audience_source.moments_sql) ──────────

_MOMENTS_HEAD = "SELECT COUNT(*) AS n_rows, COUNT(DISTINCT _abk_m."


def serve_moments(query: str, run_inner) -> list[dict[str, Any]] | None:
    """Answer a ``moments_sql`` wrapper by running its inner SQL and aggregating here.

    A fake that serves per-unit metric SQL by pattern cannot execute the
    aggregate the plan now wraps around it; this unwraps the derived tables
    (``as_derived_table``'s ``(\\n…\\n) alias`` shape), runs each through the
    fake's own ``execute_query`` and computes what the warehouse would:
    COUNT/AVG/VAR_POP, SUM for a fraction, and the covariate LEFT JOIN with an
    absent unit at 0. ``None`` when *query* is not such a wrapper.
    """
    if not query.startswith(_MOMENTS_HEAD):
        return None
    import re as _re

    unit = _re.match(r"SELECT COUNT\(\*\) AS n_rows, COUNT\(DISTINCT _abk_m\.(\w+)\)", query)
    assert unit, query[:200]
    unit_col = unit.group(1)
    start = query.index("FROM (\n") + len("FROM (\n")
    end = query.index("\n) _abk_m")
    rows = run_inner(query[start:end])
    out: dict[str, Any] = {"n_rows": len(rows), "n_units": len({r[unit_col] for r in rows})}
    fraction = _re.search(
        r"SUM\(_abk_m\.(\w+)\) AS successes, SUM\(_abk_m\.(\w+)\) AS trials", query
    )
    if fraction:
        out["successes"] = sum(float(r[fraction.group(1)]) for r in rows)
        out["trials"] = sum(float(r[fraction.group(2)]) for r in rows)
        return [out]
    value_col = _re.search(r"COUNT\(_abk_m\.(\w+)\) AS n", query).group(1)
    values = [float(r[value_col]) for r in rows if r[value_col] is not None]
    out["n"] = len(values)
    out["mean"] = sum(values) / len(values) if values else None
    out["var_pop"] = sum((v - out["mean"]) ** 2 for v in values) / len(values) if values else None
    covariates = None
    if "\n) _abk_k ON" in query:
        k_start = query.index("LEFT JOIN (\n") + len("LEFT JOIN (\n")
        k_end = query.index("\n) _abk_k ON")
        pre = {r[unit_col]: r[value_col] for r in run_inner(query[k_start:k_end])}
        covariates = [float(pre.get(r[unit_col]) or 0.0) for r in rows]
    else:
        col = _re.search(r"AVG\(_abk_m\.(\w+)\) AS cov_mean", query)
        if col:
            covariates = [float(r[col.group(1)] or 0.0) for r in rows]
    if covariates is not None and rows:
        vals = [float(r[value_col]) for r in rows]
        c_mean = sum(covariates) / len(covariates)
        out["cov_mean"] = c_mean
        out["cov_var"] = sum((c - c_mean) ** 2 for c in covariates) / len(covariates)
        out["cross_mean"] = sum(v * c for v, c in zip(vals, covariates)) / len(vals)
    return [out]

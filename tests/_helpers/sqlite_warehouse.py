"""A real SQL engine for tests that need one: stdlib ``sqlite3`` dressed as a manager.

The in-memory fakes route queries by string matching, which cannot check a
projection abkit builds (an aggregate over a rendered metric, a cumulative
``CASE`` count). This runs the SQL. It reports the ClickHouse dialect — the
fixture default of ``dialect_of`` — and registers the three ClickHouse
spellings abkit renders (``toString``, ``varPop``, ``uniqExact``) so the
rendered text executes unchanged; databases are ATTACHed in-memory schemas,
so ``analytics.table`` resolves.
"""

from __future__ import annotations

import sqlite3
from typing import Any


class _VarPop:
    def __init__(self) -> None:
        self.n = 0
        self.total = 0.0
        self.squares = 0.0

    def step(self, value: Any) -> None:
        if value is None:
            return
        self.n += 1
        self.total += float(value)
        self.squares += float(value) ** 2

    def finalize(self) -> float | None:
        if self.n == 0:
            return None
        mean = self.total / self.n
        return max(self.squares / self.n - mean * mean, 0.0)


class SqliteWarehouse:
    """``execute_query`` over sqlite; tables live in ATTACHed schemas."""

    data_location = "analytics"
    internal_location = "abkit_internal"

    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        for schema in (self.data_location, self.internal_location):
            self.conn.execute(f"ATTACH DATABASE ':memory:' AS {schema}")
        self.conn.create_function("toString", 1, lambda v: None if v is None else str(v))
        self.conn.create_aggregate("varPop", 1, _VarPop)
        self.queries: list[str] = []

    def load(self, table: str, columns: list[str], rows: list[tuple]) -> None:
        name = f"{self.data_location}.{table}"
        self.conn.execute(f"CREATE TABLE {name} ({', '.join(columns)})")
        marks = ", ".join("?" for _ in columns)
        self.conn.executemany(f"INSERT INTO {name} VALUES ({marks})", rows)

    def execute_query(self, query: str, params: Any = None) -> list[dict[str, Any]]:
        self.queries.append(query)
        cursor = self.conn.execute(query)
        names = [d[0] for d in cursor.description or ()]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def table_exists(self, table_name: str, schema: str | None = None) -> bool:
        schema = schema or self.data_location
        rows = self.conn.execute(
            f"SELECT 1 FROM {schema}.sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchall()
        return bool(rows)

    def close(self) -> None:
        self.conn.close()

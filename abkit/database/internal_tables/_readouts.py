"""Readout-snapshot mixin: ``_ab_readouts`` + ``_ab_rollups`` (m18 RO-1).

A plain accessor, the ``_ab_notify_states`` discipline: the rows are built in
``abkit/pipeline/readout_snapshot.py`` (which decides WHAT a look says and
WHICH looks to rewrite); this file only reads the state that decision needs and
writes what it produced.

Two writes, and the difference is the whole point of the design (m18
RO-1(d)):

- **incremental** — INSERT only. The grain set at a re-evaluated look is
  stable (the comparison and pair sets are inside the readout identity), so
  ``ReplacingMergeTree(computed_at)`` replaces by key on ClickHouse and the
  version-guarded upsert replaces in place on PostgreSQL/MySQL. No per-run
  ``ALTER TABLE … DELETE`` mutation;
- **whole rewrite** — INSERT the new snapshot, THEN delete the experiment's
  rows older than its ``computed_at``. That second statement is where a grain
  that left the declared set (a narrowed family, a dropped metric) goes.

Rollups are written AFTER readouts in both: a rollup row carries the look's
``input_digest``, so it is the commit marker — a write that died between the
two leaves a look whose digest is missing or stale, which the next run
re-evaluates.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

import numpy as np

from abkit.database.internal_tables._base import _InternalTablesBase
from abkit.database.tables import (
    TABLE_READOUTS,
    TABLE_RESULTS,
    TABLE_ROLLUPS,
    get_readouts_table_model,
    get_rollups_table_model,
)
from abkit.utils.datetime_utils import to_naive_utc

#: what a caller supplies (``computed_at`` is stamped by the write)
READOUT_COLUMNS: tuple[str, ...] = tuple(
    col.name for col in get_readouts_table_model().columns if col.name != "computed_at"
)
ROLLUP_COLUMNS: tuple[str, ...] = tuple(
    col.name for col in get_rollups_table_model().columns if col.name != "computed_at"
)


class _ReadoutsMixin(_InternalTablesBase):
    def results_look_inputs(self, experiment: str) -> list[dict[str, Any]]:
        """The identity columns + ``created_at`` of EVERY ``_ab_results`` row.

        One narrow, deduped read: enough to derive the snapshot's look set
        (``readout.declared_look_set`` needs only identity columns) and each
        look's input digest, without loading the rows' SQL text. An absent
        results table answers empty — a project that never computed has no
        looks.
        """
        if not self._manager.table_exists(TABLE_RESULTS, schema=self._manager.internal_location):
            return []
        full_table_name = self._manager.get_full_table_name(TABLE_RESULTS, use_internal=True)
        rows = self._manager.execute_query(
            f"SELECT metric, method_config_id, name_1, name_2, end_ts, created_at "
            f"FROM {full_table_name}{self._manager.final_modifier} WHERE experiment = %(e)s",
            {"e": experiment},
        )
        for row in rows:
            row["end_ts"] = to_naive_utc(row.get("end_ts"))
            row["created_at"] = to_naive_utc(row.get("created_at"))
        return rows

    def readout_snapshot_state(self, experiment: str) -> dict[datetime, tuple[str, str]]:
        """``{look: (input_digest, readout_config_id)}`` as persisted.

        Read off ``_ab_rollups`` (the commit marker). A look whose rows
        disagree with each other — a write that died half-way across the main
        metrics, or two identities side by side before a rewrite's delete —
        answers an empty digest, which never equals a real one, so the look is
        re-evaluated rather than trusted.
        """
        full_table_name = self._manager.get_full_table_name(TABLE_ROLLUPS, use_internal=True)
        rows = self._manager.execute_query(
            f"SELECT end_ts, input_digest, readout_config_id "
            f"FROM {full_table_name}{self._manager.final_modifier} WHERE experiment = %(e)s",
            {"e": experiment},
        )
        state: dict[datetime, tuple[str, str]] = {}
        for row in rows:
            look = to_naive_utc(row.get("end_ts"))
            if look is None:
                continue
            value = (str(row.get("input_digest") or ""), str(row.get("readout_config_id") or ""))
            held = state.get(look)
            if held is None:
                state[look] = value
            elif held != value:
                state[look] = ("", held[1] if held[1] == value[1] else "")
        return state

    def save_readout_snapshot(
        self,
        readouts: list[dict[str, Any]],
        rollups: list[dict[str, Any]],
        computed_at: datetime,
    ) -> int:
        """Insert one write's rows, all stamped with the ONE ``computed_at``."""
        written = 0
        for table, columns, records in (
            (TABLE_READOUTS, READOUT_COLUMNS, readouts),
            (TABLE_ROLLUPS, ROLLUP_COLUMNS, rollups),
        ):
            if not records:
                continue
            for record in records:
                missing = [c for c in columns if c not in record]
                extra = [c for c in record if c not in columns]
                if missing or extra:
                    raise ValueError(
                        f"{table} record does not match the table "
                        f"(missing {missing}, unknown {extra})"
                    )
            data = {
                col: np.array([record[col] for record in records], dtype=object) for col in columns
            }
            data["computed_at"] = np.array([computed_at] * len(records), dtype=object)
            full_table_name = self._manager.get_full_table_name(table, use_internal=True)
            written += self._manager.insert_batch(full_table_name, data, conflict_strategy="ignore")
        return written

    def delete_readouts_before(self, experiment: str, computed_at: datetime) -> None:
        """A whole rewrite's second statement: drop every older row."""
        for table in (TABLE_READOUTS, TABLE_ROLLUPS):
            full_table_name = self._manager.get_full_table_name(table, use_internal=True)
            self._manager.delete_rows(
                full_table_name,
                "experiment = %(e)s AND computed_at < %(c)s",
                {"e": experiment, "c": computed_at},
                sync=True,
            )

    def delete_readout_looks(self, experiment: str, looks: Iterable[datetime]) -> None:
        """Drop looks that left ``_ab_results`` — rare, so one statement each."""
        for look in sorted(looks):
            for table in (TABLE_READOUTS, TABLE_ROLLUPS):
                full_table_name = self._manager.get_full_table_name(table, use_internal=True)
                self._manager.delete_rows(
                    full_table_name,
                    "experiment = %(e)s AND end_ts = %(t)s",
                    {"e": experiment, "t": look},
                    sync=True,
                )

    def load_readout_snapshot(self, experiment: str) -> tuple[list[dict], list[dict]]:
        """Both tables' rows for *experiment*, deduped and time-normalised.

        For tests, the exit gate and any reader inside abkit; BI reads the
        tables directly (with ``FINAL`` / ``argMax`` by ``computed_at``).
        """
        out: list[list[dict]] = []
        for table, order in (
            (TABLE_READOUTS, "metric, name_1, name_2, end_ts"),
            (TABLE_ROLLUPS, "metric, end_ts"),
        ):
            full_table_name = self._manager.get_full_table_name(table, use_internal=True)
            rows = self._manager.execute_query(
                f"SELECT * FROM {full_table_name}{self._manager.final_modifier} "
                f"WHERE experiment = %(e)s ORDER BY {order}",
                {"e": experiment},
            )
            for row in rows:
                for col in ("end_ts", "verdict_end_ts", "computed_at"):
                    if row.get(col) is not None:
                        row[col] = to_naive_utc(row[col])
            out.append(rows)
        return out[0], out[1]

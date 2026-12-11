"""Per-look cohort mixin: ``_ab_cohort_looks`` (m18 RO-2).

A plain accessor: the rows are built in ``abkit/pipeline/cohort_looks.py``;
this file reads the stored key set that decides what to delete and writes what
was produced.

Every run INSERTs every complete look × declared arm, so the grain a run
keeps is replaced by key (``ReplacingMergeTree(computed_at)`` on ClickHouse,
the version-guarded upsert on PostgreSQL/MySQL). A grain a run does NOT
rewrite — a look that left the grid, an arm that left ``variants`` — goes
through a DELETE, issued after the insert and only when the stored key set
holds one. The stored key set is read from the table itself on every run, so a
run that died between the insert and the delete leaves a stale key the next
run still sees and removes (the m18 RO-1 review lesson: the state a run trusts
must cover every grain a crash can leave behind).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

import numpy as np

from abkit.database.internal_tables._base import _InternalTablesBase
from abkit.database.tables import TABLE_COHORT_LOOKS, get_cohort_looks_table_model
from abkit.utils.datetime_utils import to_naive_utc

#: what a caller supplies (``computed_at`` is stamped by the write)
COHORT_LOOK_COLUMNS: tuple[str, ...] = tuple(
    col.name for col in get_cohort_looks_table_model().columns if col.name != "computed_at"
)


class _CohortLooksMixin(_InternalTablesBase):
    def cohort_look_keys(self, experiment: str) -> tuple[set[datetime], set[str]]:
        """The stored looks and arms of *experiment* — what a run may have to delete."""
        full_table_name = self._manager.get_full_table_name(TABLE_COHORT_LOOKS, use_internal=True)
        looks: set[datetime] = set()
        variants: set[str] = set()
        for row in self._manager.execute_query(
            f"SELECT DISTINCT end_ts, variant FROM {full_table_name}"
            f"{self._manager.final_modifier} WHERE experiment = %(e)s",
            {"e": experiment},
        ):
            look = to_naive_utc(row.get("end_ts"))
            if look is not None:
                looks.add(look)
            if row.get("variant") is not None:
                variants.add(str(row["variant"]))
        return looks, variants

    def save_cohort_looks(self, records: list[dict[str, Any]], computed_at: datetime) -> int:
        """Insert one run's rows, all stamped with the ONE ``computed_at``."""
        if not records:
            return 0
        for record in records:
            missing = [c for c in COHORT_LOOK_COLUMNS if c not in record]
            extra = [c for c in record if c not in COHORT_LOOK_COLUMNS]
            if missing or extra:
                raise ValueError(
                    f"{TABLE_COHORT_LOOKS} record does not match the table "
                    f"(missing {missing}, unknown {extra})"
                )
        data = {
            col: np.array([record[col] for record in records], dtype=object)
            for col in COHORT_LOOK_COLUMNS
        }
        data["computed_at"] = np.array([computed_at] * len(records), dtype=object)
        full_table_name = self._manager.get_full_table_name(TABLE_COHORT_LOOKS, use_internal=True)
        return self._manager.insert_batch(full_table_name, data, conflict_strategy="ignore")

    def delete_cohort_looks(
        self, experiment: str, looks: Iterable[datetime] = (), variants: Iterable[str] = ()
    ) -> None:
        """Drop whole looks and whole arms that left the grid — rare, one statement each."""
        full_table_name = self._manager.get_full_table_name(TABLE_COHORT_LOOKS, use_internal=True)
        for look in sorted(looks):
            self._manager.delete_rows(
                full_table_name,
                "experiment = %(e)s AND end_ts = %(t)s",
                {"e": experiment, "t": look},
                sync=True,
            )
        for variant in sorted(variants):
            self._manager.delete_rows(
                full_table_name,
                "experiment = %(e)s AND variant = %(v)s",
                {"e": experiment, "v": variant},
                sync=True,
            )

    def load_cohort_looks(self, experiment: str) -> list[dict[str, Any]]:
        """The experiment's rows, deduped and time-normalised (tests, the exit gate)."""
        full_table_name = self._manager.get_full_table_name(TABLE_COHORT_LOOKS, use_internal=True)
        rows = self._manager.execute_query(
            f"SELECT * FROM {full_table_name}{self._manager.final_modifier} "
            "WHERE experiment = %(e)s ORDER BY end_ts, variant",
            {"e": experiment},
        )
        for row in rows:
            for col in ("end_ts", "computed_at"):
                if row.get(col) is not None:
                    row[col] = to_naive_utc(row[col])
        return rows

"""Experiment catalog mixin: ``_ab_experiments`` operations.

INFORMATIONAL table (BI joins descriptions/metadata from here; the pipeline
never reads it back for decisions). Callers pass a fully-prepared flat record
— JSON-typed fields (cadence, variants, expected_split, comparisons, tags)
must already be canonical-JSON strings via ``json_dumps_sorted``.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from abkit.database.internal_tables._base import _InternalTablesBase
from abkit.database.tables import TABLE_EXPERIMENTS
from abkit.utils.datetime_utils import now_utc_naive


class _ExperimentsMixin(_InternalTablesBase):
    #: record keys the caller must supply (created_at/updated_at are stamped here)
    _EXPERIMENT_FIELDS = (
        "experiment",
        "description",
        "status",
        "is_actual",
        "start_ts",
        "horizon_ts",
        "unit_key",
        "cadence",
        "interval_anchor",
        "data_lag_seconds",
        "timezone",
        "variants",
        "control",
        "expected_split",
        "alpha",
        "correction",
        "contrasts",
        "sequential_enabled",
        "sequential_scheme",
        "stabilization_days",
        "guardrail_policy",
        "guardrail_correction",
        "secondary_correction",
        "readout_config_id",
        "comparisons",
        "path",
        "tags",
        "owner",
        "external_id",
    )

    def upsert_experiment(self, record: dict[str, Any]) -> None:
        """Replace the catalog row for ``record["experiment"]``.

        ``created_at`` is preserved from an existing row (first-seen time);
        ``updated_at`` is stamped now.
        """
        missing = [f for f in self._EXPERIMENT_FIELDS if f not in record]
        if missing:
            raise ValueError(f"experiment record is missing fields: {missing}")
        # ...and the other direction, which `save_results` has always checked
        # and this writer did not: the projection below is a whitelist, so a
        # field added to `catalog_record` but not here was DROPPED in silence.
        # That is how m13 STAT-1b shipped a `contrasts` column the catalog
        # never wrote (found by the STAT-6 gate) — BI would have read the
        # type default for every experiment and been unable to tell a narrowed
        # family from an incomplete run, which is the one thing it was added
        # for.
        extra = [f for f in record if f not in self._EXPERIMENT_FIELDS]
        if extra:
            raise ValueError(
                f"experiment record has fields the catalog would drop: {extra} "
                "(add them to _EXPERIMENT_FIELDS and to the table model)"
            )

        existing = self.get_experiment(record["experiment"])
        now = now_utc_naive()
        created_at = existing["created_at"] if existing else now

        full_record = {f: record[f] for f in self._EXPERIMENT_FIELDS}
        full_record["created_at"] = created_at
        full_record["updated_at"] = now

        full_table_name = self._manager.get_full_table_name(TABLE_EXPERIMENTS, use_internal=True)
        data = {col: np.array([value], dtype=object) for col, value in full_record.items()}
        # sync=True: an async ClickHouse delete would leave transient duplicate
        # catalog rows that no reader dedups (once-per-run write; cost negligible)
        self._manager.upsert_record(
            full_table_name, {"experiment": record["experiment"]}, data, sync=True
        )

    def get_experiment(self, experiment: str) -> dict | None:
        """Return the catalog row for *experiment*, or None."""
        full_table_name = self._manager.get_full_table_name(TABLE_EXPERIMENTS, use_internal=True)
        rows = self._manager.execute_query(
            f"SELECT * FROM {full_table_name} WHERE experiment = %(e)s",
            {"e": experiment},
        )
        return rows[0] if rows else None

    def list_experiments(self) -> list[dict]:
        """Return every catalog row (for ``abk clean --orphaned-experiments``)."""
        full_table_name = self._manager.get_full_table_name(TABLE_EXPERIMENTS, use_internal=True)
        return self._manager.execute_query(f"SELECT * FROM {full_table_name}")

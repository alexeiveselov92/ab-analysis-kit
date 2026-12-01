"""The hosted door's persisted state: jobs and the audit log (m17 D13, APP-5).

**One store per project, one connection, one writer per job.**

- The store owns its own warehouse connection (never a pool slot), opened
  lazily, under one lock. Platform writes are tiny and rare, and a dedicated
  connection keeps them off the read pool. It is also the one connection the
  ``_ab_jobs`` / ``_ab_audit_log`` schema is registered on, so the insert path
  knows the tables.
- A job's record is written only from the job's PUMP thread
  (:meth:`JobRecorder.hooks`): "running" at start, then exactly one terminal
  write. A write from the request thread could land "running" after a
  fast-failing child's "failed". The ``updated_at`` version comes from one
  per-project clock, strictly increasing.
- The audit log is append-only: one row per write ATTEMPT, ok, refused, denied
  or error.

Nothing here takes the pipeline lock, and nothing computes a statistic.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from abkit.control.serialize import to_jsonable

if TYPE_CHECKING:
    from abkit.control.actions import ActionEvent
    from abkit.database.manager import BaseDatabaseManager
    from abkit.tuning.jobs import Job

#: what a CLI result line starts with (``abkit.cli._output.RESULT_LINE_PREFIX``,
#: restated: the control layer never imports ``abkit.cli``)
RESULT_LINE_PREFIX = "::abk-result::"
#: lines of a finished job's log kept in its record (the replica that ran it
#: keeps the full buffer in memory while it lives)
LOG_TAIL_LINES = 60
#: a record still "running" this long after it started is reported but no
#: longer blocks clean/unlock: its replica most likely died mid-job
STALE_RUNNING_AFTER = timedelta(hours=12)
#: the most records ``list_jobs`` returns
MAX_LISTED_JOBS = 100


def replica_id() -> str:
    """This process, as a record names it: ``host:pid``."""
    return f"{socket.gethostname()}:{os.getpid()}"


def _utc(value: Any) -> datetime | None:
    from abkit.utils.datetime_utils import to_naive_utc

    return to_naive_utc(value) if value is not None else None


def summarize_results(results: list[dict[str, Any]], status: str) -> str | None:
    """One outcome word for a job from its CLI result lines.

    ``locked`` outranks everything but a failure: a run that collided with
    another computed nothing, whatever its exit code says (m17 §0.2 point 4).
    """
    statuses = {str(r.get("status")) for r in results}
    if "failed" in statuses:
        return "failed"
    if "locked" in statuses:
        return "locked"
    if statuses and statuses <= {"completed", "skipped"}:
        return "completed" if "completed" in statuses else "skipped"
    if status in ("failed", "stopped"):
        return status
    return None


class PlatformStore:
    """``_ab_jobs`` + ``_ab_audit_log`` for one project."""

    def __init__(
        self,
        project: str,
        manager_factory: Callable[[], BaseDatabaseManager],
        *,
        replica: str | None = None,
    ) -> None:
        self.project = project
        self.replica = replica or replica_id()
        self._factory = manager_factory
        self._manager: BaseDatabaseManager | None = None
        self._lock = threading.Lock()
        self._last_version: datetime | None = None

    # ── connection + schema ──────────────────────────────────────────────

    def _mgr(self) -> BaseDatabaseManager:
        if self._manager is None:
            self._manager = self._factory()
            self._register()
        return self._manager

    def _register(self) -> None:
        from abkit.database.tables import PLATFORM_TABLES

        assert self._manager is not None
        for name, factory in PLATFORM_TABLES.items():
            full = self._manager.get_full_table_name(name, use_internal=True)
            self._manager.register_table(full, factory())

    def ensure_tables(self) -> None:
        """Create the platform tables (``abk serve --enable-writes`` only)."""
        from abkit.database.tables import PLATFORM_TABLES

        with self._lock:
            manager = self._mgr()
            for name, factory in PLATFORM_TABLES.items():
                full = manager.get_full_table_name(name, use_internal=True)
                model = factory()
                if not manager.table_exists(name, schema=manager.internal_location):
                    manager.create_table(full, model, if_not_exists=True)
                else:
                    manager.ensure_columns(full, model)

    def close(self) -> None:
        with self._lock:
            if self._manager is not None:
                self._manager.close()
                self._manager = None

    def _version(self) -> datetime:
        """Strictly increasing per project: two writes in one millisecond must
        still order, or an equal-version tie re-opens the LWW question."""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        now = now.replace(microsecond=(now.microsecond // 1000) * 1000)
        if self._last_version is not None and now <= self._last_version:
            now = self._last_version + timedelta(milliseconds=1)
        self._last_version = now
        return now

    # ── jobs ─────────────────────────────────────────────────────────────

    def write_job(self, record: dict[str, Any]) -> None:
        import numpy as np

        from abkit.database.tables import TABLE_JOBS

        with self._lock:
            manager = self._mgr()
            row = {**record, "project": self.project, "updated_at": self._version()}
            full = manager.get_full_table_name(TABLE_JOBS, use_internal=True)
            data = {column: np.array([value], dtype=object) for column, value in row.items()}
            manager.upsert_record(
                full, {"project": self.project, "job_id": row["job_id"]}, data, sync=True
            )

    def _select_jobs(self, where: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        from abkit.database.tables import TABLE_JOBS

        with self._lock:
            manager = self._mgr()
            full = manager.get_full_table_name(TABLE_JOBS, use_internal=True)
            rows = manager.execute_query(
                f"SELECT * FROM {full} WHERE project = %(project)s{where}",
                {"project": self.project, **params},
            )
        # ClickHouse keeps pre-merge duplicates: the freshest row per job wins
        latest: dict[str, dict[str, Any]] = {}
        for row in rows:
            current = latest.get(row["job_id"])
            if current is None or (_utc(row["updated_at"]) or datetime.min) > (
                _utc(current["updated_at"]) or datetime.min
            ):
                latest[row["job_id"]] = row
        return [self._shape(row) for row in latest.values()]

    @staticmethod
    def _shape(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        for column in ("started_at", "finished_at", "updated_at"):
            out[column] = _utc(out.get(column))
        for column in ("results", "log_tail"):
            raw = out.get(column)
            out[column] = json.loads(raw) if raw else ([] if column == "log_tail" else None)
        return out

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        rows = self._select_jobs(" AND job_id = %(job_id)s", {"job_id": job_id})
        return rows[0] if rows else None

    def list_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._select_jobs("", {})
        rows.sort(key=lambda r: r["started_at"] or datetime.min, reverse=True)
        return rows[: max(1, min(limit, MAX_LISTED_JOBS))]

    def running_jobs(self, *, now: datetime | None = None) -> tuple[list[dict], list[dict]]:
        """``(active, stale)``: running records, split at :data:`STALE_RUNNING_AFTER`."""
        rows = self._select_jobs(" AND status = %(status)s", {"status": "running"})
        current = now or datetime.now(timezone.utc).replace(tzinfo=None)
        active = [
            r for r in rows if r["started_at"] and current - r["started_at"] < STALE_RUNNING_AFTER
        ]
        stale = [r for r in rows if r not in active]
        return active, stale

    # ── audit ────────────────────────────────────────────────────────────

    def audit(self, event: ActionEvent) -> None:
        """Append one attempt. Raises on a write failure — the caller decides
        whether that is loud (``AuditSink`` logs it)."""
        import numpy as np

        from abkit.database.tables import TABLE_AUDIT_LOG

        row = {
            "event_id": secrets.token_hex(16),
            "project": event.project,
            "at": datetime.now(timezone.utc).replace(tzinfo=None),
            "actor": event.actor.identity,
            "via": event.actor.via,
            "action": event.action,
            "target": event.target,
            "outcome": event.outcome,
            "error": event.error,
            "detail": (
                json.dumps(to_jsonable(event.detail), sort_keys=True) if event.detail else None
            ),
        }
        with self._lock:
            manager = self._mgr()
            full = manager.get_full_table_name(TABLE_AUDIT_LOG, use_internal=True)
            manager.insert_batch(full, {k: np.array([v], dtype=object) for k, v in row.items()})


class JobRecorder:
    """The single writer of a project's job records, as registry hooks."""

    def __init__(self, store: PlatformStore, log: Callable[[str], None] | None = None) -> None:
        self.store = store
        self._log = log or (lambda _line: None)
        self._results: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def hooks(self) -> dict[str, Callable[..., None]]:
        return {"on_start": self._on_start, "on_line": self._on_line, "on_finish": self._on_finish}

    def _base(self, job: Job) -> dict[str, Any]:
        return {
            "job_id": job.id,
            "kind": job.kind,
            "experiment": job.experiment,
            "actor": job.meta.get("actor"),
            "via": str(job.meta.get("via") or "mcp"),
            "label": job.label,
            "replica": self.store.replica,
            "started_at": datetime.fromtimestamp(job.started_at / 1000, tz=timezone.utc).replace(
                tzinfo=None
            ),
        }

    def _write(self, record: dict[str, Any]) -> None:
        try:
            self.store.write_job(record)
        except Exception as exc:  # noqa: BLE001 - a lost record must be LOUD, not fatal
            self._log(
                f"  [serve] could not persist job {record.get('job_id')}: "
                f"{type(exc).__name__}: {exc}"
            )

    def _on_start(self, job: Job) -> None:
        self._write(
            {
                **self._base(job),
                "status": "running",
                "outcome": None,
                "results": None,
                "returncode": None,
                "log_tail": None,
                "finished_at": None,
            }
        )

    def _on_line(self, job: Job, line: str) -> None:
        if not line.startswith(RESULT_LINE_PREFIX):
            return
        try:
            payload = json.loads(line[len(RESULT_LINE_PREFIX) :])
        except ValueError:
            return
        if isinstance(payload, dict):
            with self._lock:
                self._results.setdefault(job.id, []).append(payload)

    def _on_finish(self, job: Job) -> None:
        with self._lock:
            results = self._results.pop(job.id, [])
        with job.lock:
            status, returncode, finished = job.status, job.returncode, job.finished_at
            tail = [line for line in job.lines if not line.startswith(RESULT_LINE_PREFIX)]
        self._write(
            {
                **self._base(job),
                "status": status,
                "outcome": summarize_results(results, status),
                "results": json.dumps(results, sort_keys=True, default=str) if results else None,
                "returncode": returncode,
                "log_tail": json.dumps(tail[-LOG_TAIL_LINES:]),
                "finished_at": (
                    datetime.fromtimestamp(finished / 1000, tz=timezone.utc).replace(tzinfo=None)
                    if finished
                    else None
                ),
            }
        )


__all__ = [
    "LOG_TAIL_LINES",
    "RESULT_LINE_PREFIX",
    "STALE_RUNNING_AFTER",
    "JobRecorder",
    "PlatformStore",
    "replica_id",
    "summarize_results",
]

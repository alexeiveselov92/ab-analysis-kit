"""The hosted door's persisted state: jobs and the audit log (m17 D13, APP-5).

**One store per project, one connection, one record per job.**

- The store owns its OWN warehouse connection (never a read-pool slot), opened
  lazily under one lock, with the door's statement timeout. A broken connection
  is closed and reopened once per call (a MySQL ``wait_timeout``, a restarted
  PostgreSQL); a closed store refuses rather than silently reopening.
- A job's record is written TWICE, in an order nothing can invert:
  1. "running", on the spawning thread, BEFORE the child exists
     (:meth:`JobRecorder.on_create`). If it cannot be written, nothing is
     started — a job no other replica can see is a job the cross-replica guard
     cannot respect.
  2. the terminal state, on the job's pump thread after the child exits
     (:meth:`JobRecorder.on_finish`); or on the spawning thread when the spawn
     itself failed after step 1 (:meth:`JobRecorder.on_abort`).
  The ``updated_at`` version comes from one strictly increasing per-project
  clock.
- The audit log is append-only: one row per write ATTEMPT.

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
from typing import TYPE_CHECKING, Any, TypeVar

from abkit.control.errors import UnavailableError
from abkit.control.serialize import to_jsonable

if TYPE_CHECKING:
    from abkit.control.actions import ActionEvent
    from abkit.database.manager import BaseDatabaseManager
    from abkit.tuning.jobs import Job

T = TypeVar("T")

#: what a CLI result line starts with (``abkit.cli._output.RESULT_LINE_PREFIX``,
#: restated: the control layer never imports ``abkit.cli`` — a test pins the two)
RESULT_LINE_PREFIX = "::abk-result::"
#: the job kinds whose CLI prints result lines (``abk unlock``/``clean`` do not)
RESULT_LINE_KINDS = frozenset({"run", "validate"})
#: a finished job's record keeps this much of its log (MySQL maps an unsized
#: String to TEXT, 64 KB — and JSON escapes a box-drawing char to 6 bytes)
LOG_TAIL_LINES = 60
MAX_LINE_CHARS = 400
MAX_TAIL_CHARS = 8_000
MAX_RESULT_ERROR_CHARS = 500
#: a record still "running" this long after it started is reported but no
#: longer blocks clean/unlock: its replica most likely died mid-job
STALE_RUNNING_AFTER = timedelta(hours=12)
#: the most records ``list_jobs`` returns
MAX_LISTED_JOBS = 100
#: terminal states a job record can end in
TERMINAL = frozenset({"done", "failed", "stopped", "not_started", "abandoned"})


def replica_id() -> str:
    """This process, per BOOT: ``host:pid:token``. ``host:pid`` alone repeats
    when a container runs as pid 1, which would make a restarted replica look
    like the one that died."""
    return f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"


def _utc(value: Any) -> datetime | None:
    from abkit.utils.datetime_utils import to_naive_utc

    return to_naive_utc(value) if value is not None else None


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def summarize_results(
    results: list[dict[str, Any]], status: str, *, expects_results: bool = True
) -> str:
    """One outcome word for a job.

    From the CLI's result lines when the kind prints them: ``failed`` outranks
    ``locked`` outranks ``completed``/``skipped`` — a run that collided computed
    nothing, whatever its exit code (m17 §0.2 point 4). A run/validate that
    exited 0 WITHOUT a line ("Nothing selected.", a crash before its outcome
    loop) is ``no_result``, never a silent success. Kinds that print no line
    report their process status.
    """
    statuses = {str(r.get("status")) for r in results}
    if "failed" in statuses:
        return "failed"
    if "locked" in statuses:
        return "locked"
    if statuses and statuses <= {"completed", "skipped"}:
        return "completed" if "completed" in statuses else "skipped"
    if status != "done":
        return status
    return "no_result" if expects_results else "completed"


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
        self._closed = False

    # ── connection + schema ──────────────────────────────────────────────

    def _mgr(self) -> BaseDatabaseManager:
        if self._closed:
            raise UnavailableError(f"project {self.project!r}: the platform store is closed")
        if self._manager is None:
            manager = self._factory()
            from abkit.database.tables import PLATFORM_TABLES

            for name, factory in PLATFORM_TABLES.items():
                full = manager.get_full_table_name(name, use_internal=True)
                manager.register_table(full, factory())
            self._manager = manager
        return self._manager

    def _drop(self) -> None:
        manager, self._manager = self._manager, None
        if manager is not None:
            try:
                manager.close()
            except Exception:  # noqa: BLE001 - it is broken already
                pass

    def _call(self, body: Callable[[BaseDatabaseManager], T]) -> T:
        """Run *body* on the store's connection; a failure drops the connection
        and retries ONCE on a fresh one (a dead connection is never kept)."""
        with self._lock:
            try:
                return body(self._mgr())
            except UnavailableError:
                raise
            except Exception:  # noqa: BLE001 - retried once, then raised
                self._drop()
            return body(self._mgr())

    def ensure_tables(self) -> None:
        """Create the platform tables (``abk serve --enable-writes`` only)."""
        from abkit.database.tables import PLATFORM_TABLES

        def body(manager: BaseDatabaseManager) -> None:
            for name, factory in PLATFORM_TABLES.items():
                full = manager.get_full_table_name(name, use_internal=True)
                model = factory()
                if not manager.table_exists(name, schema=manager.internal_location):
                    manager.create_table(full, model, if_not_exists=True)
                else:
                    manager.ensure_columns(full, model)

        self._call(body)

    def close(self) -> None:
        """Close for good: a late write after this is refused, never a new
        connection nobody will close."""
        with self._lock:
            self._closed = True
            self._drop()

    def _version(self) -> datetime:
        """Strictly increasing per project: two writes in one millisecond must
        still order, or an equal-version tie re-opens the LWW question."""
        now = _now()
        now = now.replace(microsecond=(now.microsecond // 1000) * 1000)
        if self._last_version is not None and now <= self._last_version:
            now = self._last_version + timedelta(milliseconds=1)
        self._last_version = now
        return now

    # ── jobs ─────────────────────────────────────────────────────────────

    def write_job(self, record: dict[str, Any]) -> None:
        import numpy as np

        from abkit.database.tables import TABLE_JOBS

        def body(manager: BaseDatabaseManager) -> None:
            row = {**record, "project": self.project, "updated_at": self._version()}
            full = manager.get_full_table_name(TABLE_JOBS, use_internal=True)
            data = {column: np.array([value], dtype=object) for column, value in row.items()}
            manager.upsert_record(
                full, {"project": self.project, "job_id": row["job_id"]}, data, sync=True
            )

        self._call(body)

    def _select_jobs(self, where: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        from abkit.database.tables import TABLE_JOBS

        def body(manager: BaseDatabaseManager) -> list[dict[str, Any]]:
            full = manager.get_full_table_name(TABLE_JOBS, use_internal=True)
            return manager.execute_query(
                f"SELECT * FROM {full} WHERE project = %(project)s{where}",
                {"project": self.project, **params},
            )

        rows = self._call(body)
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
        current = now or _now()
        active = [
            r for r in rows if r["started_at"] and current - r["started_at"] < STALE_RUNNING_AFTER
        ]
        stale = [r for r in rows if r not in active]
        return active, stale

    def abandon(self, record: dict[str, Any], by: str) -> None:
        """Close a running record whose job is known dead (an admin's explicit,
        confirmed decision — the writer that should have closed it is gone).
        If the job is in fact alive, its own terminal write lands later and wins."""
        terminal = {
            k: record.get(k)
            for k in ("job_id", "kind", "experiment", "actor", "via", "label", "replica")
        }
        self.write_job(
            {
                **terminal,
                "status": "abandoned",
                "outcome": "abandoned",
                "results": json.dumps([{"abandoned_by": by}]),
                "returncode": None,
                "log_tail": None,
                "started_at": record.get("started_at") or _now(),
                "finished_at": _now(),
            }
        )

    # ── audit ────────────────────────────────────────────────────────────

    def audit(self, event: ActionEvent) -> None:
        """Append one attempt. Raises on a write failure — the caller decides
        whether that is loud (the door's sink logs it)."""
        import numpy as np

        from abkit.database.tables import TABLE_AUDIT_LOG

        row = {
            "event_id": secrets.token_hex(16),
            "project": event.project,
            "at": _now(),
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

        def body(manager: BaseDatabaseManager) -> None:
            full = manager.get_full_table_name(TABLE_AUDIT_LOG, use_internal=True)
            manager.insert_batch(full, {k: np.array([v], dtype=object) for k, v in row.items()})

        self._call(body)

    def list_audit(self, limit: int) -> list[dict[str, Any]]:
        """The project's newest audit rows, newest first (*limit* is validated
        by the caller: it is interpolated, as a LIMIT cannot be a parameter on
        every backend)."""
        from abkit.database.tables import TABLE_AUDIT_LOG

        count = int(limit)

        def body(manager: BaseDatabaseManager) -> list[dict[str, Any]]:
            full = manager.get_full_table_name(TABLE_AUDIT_LOG, use_internal=True)
            return manager.execute_query(
                f"SELECT * FROM {full} WHERE project = %(project)s ORDER BY at DESC "
                f"LIMIT {count}",
                {"project": self.project},
            )

        rows = []
        for row in self._call(body):
            out = dict(row)
            out["at"] = _utc(out.get("at"))
            detail = out.get("detail")
            out["detail"] = json.loads(detail) if detail else None
            rows.append(out)
        return rows

    def token_used(self, action: str, digest: str) -> bool:
        """Whether a confirm token (by digest) already confirmed an ``ok`` action."""
        from abkit.database.tables import TABLE_AUDIT_LOG

        def body(manager: BaseDatabaseManager) -> list[dict[str, Any]]:
            full = manager.get_full_table_name(TABLE_AUDIT_LOG, use_internal=True)
            return manager.execute_query(
                f"SELECT * FROM {full} WHERE project = %(project)s AND action = %(action)s "
                "AND outcome = %(outcome)s",
                {"project": self.project, "action": action, "outcome": "ok"},
            )

        for row in self._call(body):
            detail = row.get("detail")
            if detail and json.loads(detail).get("confirm") == digest:
                return True
        return False


def _cap(line: str) -> str:
    return line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + "…"


def _tail(lines: list[str]) -> list[str]:
    kept: list[str] = []
    size = 0
    for line in reversed([_cap(x) for x in lines if not x.startswith(RESULT_LINE_PREFIX)]):
        if len(kept) >= LOG_TAIL_LINES or size + len(line) > MAX_TAIL_CHARS:
            break
        kept.append(line)
        size += len(line)
    return list(reversed(kept))


class JobRecorder:
    """The writer of a project's job records, as registry hooks."""

    def __init__(self, store: PlatformStore, log: Callable[[str], None] | None = None) -> None:
        self.store = store
        self._log = log or (lambda _line: None)
        self._results: dict[str, list[dict[str, Any]]] = {}
        #: what on_create recorded, for on_abort's terminal write
        self._created: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def hooks(self) -> dict[str, Callable[..., None]]:
        return {
            "on_create": self.on_create,
            "on_abort": self.on_abort,
            "on_line": self.on_line,
            "on_finish": self.on_finish,
        }

    def _base(
        self,
        job_id: str,
        kind: str,
        label: str,
        experiment: str | None,
        meta: dict[str, Any],
        started_at: datetime,
    ) -> dict[str, Any]:
        return {
            "job_id": job_id,
            "kind": kind,
            "experiment": experiment,
            "actor": meta.get("actor"),
            "via": str(meta.get("via") or "mcp"),
            "label": label,
            "replica": self.store.replica,
            "started_at": started_at,
        }

    def on_create(
        self, job_id: str, kind: str, label: str, experiment: str | None, meta: dict[str, Any]
    ) -> None:
        """Persist "running" BEFORE the child exists; refuse the job otherwise."""
        base = self._base(job_id, kind, label, experiment, meta, _now())
        with self._lock:
            self._created[job_id] = base
        try:
            self.store.write_job(
                {
                    **base,
                    "status": "running",
                    "outcome": None,
                    "results": None,
                    "returncode": None,
                    "log_tail": None,
                    "finished_at": None,
                }
            )
        except Exception as exc:  # noqa: BLE001 - surfaced as "nothing started"
            raise UnavailableError(
                f"could not record the job ({type(exc).__name__}) — nothing was started"
            ) from exc

    def _terminal(self, record: dict[str, Any]) -> None:
        try:
            self.store.write_job(record)
        except Exception as exc:  # noqa: BLE001 - LOUD: this record now needs an admin
            self._log(
                f"  [serve] JOB RECORD STUCK: could not write the end of job "
                f"{record.get('job_id')} ({type(exc).__name__}: {exc}); it reads 'running' "
                "until an admin abandons it through preview_unlock/preview_clean"
            )

    def on_abort(self, job_id: str, error: BaseException) -> None:
        with self._lock:
            base = self._created.pop(job_id, None) or {
                "job_id": job_id,
                "kind": "run",
                "experiment": None,
                "actor": None,
                "via": "mcp",
                "label": "(not started)",
                "replica": self.store.replica,
                "started_at": _now(),
            }
        self._terminal(
            {
                **base,
                "status": "not_started",
                "outcome": "not_started",
                "results": json.dumps([{"error": type(error).__name__}]),
                "returncode": None,
                "log_tail": None,
                "finished_at": _now(),
            }
        )

    def on_line(self, job: Job, line: str) -> None:
        """Collect the CLI's result lines — only ones that are about THIS job.

        The log is merged stdout+stderr, and an error message can carry any
        text; a line is accepted only when its command is the job's kind and its
        experiment the job's experiment.
        """
        if job.kind not in RESULT_LINE_KINDS or not line.startswith(RESULT_LINE_PREFIX):
            return
        try:
            payload = json.loads(line[len(RESULT_LINE_PREFIX) :])
        except ValueError:
            return
        if not isinstance(payload, dict):
            return
        if payload.get("command") != job.kind or payload.get("experiment") != job.experiment:
            return
        if payload.get("error"):
            payload["error"] = str(payload["error"])[:MAX_RESULT_ERROR_CHARS]
        with self._lock:
            self._results.setdefault(job.id, []).append(payload)

    def on_finish(self, job: Job) -> None:
        with self._lock:
            results = self._results.pop(job.id, [])
            self._created.pop(job.id, None)
        with job.lock:
            status, returncode, finished = job.status, job.returncode, job.finished_at
            tail = _tail(list(job.lines))
        self._terminal(
            {
                **self._base(
                    job.id,
                    job.kind,
                    job.label,
                    job.experiment,
                    job.meta,
                    datetime.fromtimestamp(job.started_at / 1000, tz=timezone.utc).replace(
                        tzinfo=None
                    ),
                ),
                "status": status,
                "outcome": summarize_results(
                    results, status, expects_results=job.kind in RESULT_LINE_KINDS
                ),
                "results": json.dumps(results, sort_keys=True, default=str) if results else None,
                "returncode": returncode,
                "log_tail": json.dumps(tail),
                "finished_at": (
                    datetime.fromtimestamp(finished / 1000, tz=timezone.utc).replace(tzinfo=None)
                    if finished
                    else _now()
                ),
            }
        )


__all__ = [
    "LOG_TAIL_LINES",
    "RESULT_LINE_KINDS",
    "RESULT_LINE_PREFIX",
    "STALE_RUNNING_AFTER",
    "TERMINAL",
    "JobRecorder",
    "PlatformStore",
    "replica_id",
    "summarize_results",
]

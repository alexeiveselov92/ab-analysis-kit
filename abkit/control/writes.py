"""The hosted door's writes (m17 APP-5): role-checked, two-step, audited.

Each write is a real ``abk`` subprocess through :mod:`abkit.control.actions`
(the m11 launcher discipline): nothing here runs the pipeline, computes a
statistic or takes the pipeline lock — the child takes its own, as if typed.

**Who may.** A caller with no identity may only read; every write names the
role it needs (D5) and refuses anyone below it, audited as ``denied``.
Identities are compared lower-case, and recorded lower-case, so one person is
one auditee.

**Everything after the role check is audited.** The checks that decide whether
a job may start — the confirm token, the busy guard, "did the call already
time out" — run as the action's ``gate``, INSIDE its audit: a refusal is
``refused``, a failing store is ``error``, and a started job is ``ok`` with its
``job_id``. One path, no gaps.

**Two steps for the destructive ones.** ``preview_unlock`` / ``preview_clean``
show what would happen and issue a confirm token bound to the action, project,
experiment, person and parameters — the jobs the caller chose to ABANDON, and
for clean the preview's own dry-run job. ``unlock`` / ``clean`` act only with a
matching, unexpired token, and a token confirms ONCE (its digest is checked
against the audit log's ``ok`` rows; two replicas confirming the same token in
the same instant is the residual race).

**Not beside anything that runs.** ``unlock`` and ``clean`` are refused while
any ``_ab_jobs`` record of the project is ``running`` on ANY replica (D13),
except the ones the confirmed token names as abandoned (a job whose replica
died) and clean's own dry run. ``run`` and ``validate`` are refused while an
``unlock`` or ``clean`` runs. A record stuck past ``STALE_RUNNING_AFTER`` no
longer blocks. A terminal ``abk run`` started outside the platform is invisible
here — the documented residual race.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from abkit.control import actions
from abkit.control.actor import Actor
from abkit.control.errors import (
    ConflictError,
    ForbiddenError,
    InvalidRequestError,
    NotFoundError,
    NotReadyError,
    UnavailableError,
)
from abkit.control.roles import Role
from abkit.control.serialize import to_jsonable

if TYPE_CHECKING:
    from abkit.control.confirm import Confirmer
    from abkit.control.platform import PlatformStore
    from abkit.control.project import ProjectHandle
    from abkit.control.roles import RoleBook

#: jobs that change what a run would read or whose lock it would take
_MAINTENANCE_KINDS = frozenset({"unlock", "clean"})


@dataclass(frozen=True)
class WriteContext:
    """What the hosted door hands every write: roles, confirmations, the argv
    prefix of the ``abk`` a job runs, and each project's store."""

    roles: RoleBook
    confirmer: Confirmer
    prefix: Sequence[str]
    stores: dict[str, PlatformStore]

    def store(self, handle: ProjectHandle) -> PlatformStore:
        store = self.stores.get(handle.name)
        if store is None:
            raise NotReadyError(f"project {handle.name!r} has no platform store — writes are off")
        return store


def _emit(
    handle: ProjectHandle, actor: Actor, action: str, target: str | None, **event: Any
) -> None:
    actions._emit(  # noqa: SLF001 — the one audit path, shared with the actions module
        handle,
        actions.ActionEvent(
            actor=actor, action=action, project=handle.name, target=target, **event
        ),
    )


def require(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    role: Role,
    action: str,
    target: str | None,
) -> Actor:
    """The caller as an :class:`Actor`, or a ``denied`` audit row and a 403."""
    if identity is None or not identity.strip():
        why = (
            f"{action} needs an identity — the gateway sent none, and an anonymous "
            "caller may only read"
        )
        _emit(handle, Actor(identity=None, via="mcp"), action, target, outcome="denied", error=why)
        raise ForbiddenError(why)
    actor = Actor(identity=identity.strip().lower(), via="mcp")
    if not ctx.roles.allows(actor.identity, role):
        why = f"{action} needs the {role} role, which {actor.identity} does not have"
        _emit(handle, actor, action, target, outcome="denied", error=why)
        raise ForbiddenError(why)
    return actor


def _not_timed_out(cancelled: threading.Event | None, action: str) -> None:
    if cancelled is not None and cancelled.is_set():
        raise UnavailableError(
            f"{action} was not started: the call had already timed out (nothing ran)"
        )


# ── jobs ────────────────────────────────────────────────────────────────────


def _run_gate(
    handle: ProjectHandle, ctx: WriteContext, action: str, cancelled: threading.Event | None
) -> Callable[[], None]:
    def gate() -> None:
        active, _stale = ctx.store(handle).running_jobs()
        busy = [r for r in active if r["kind"] in _MAINTENANCE_KINDS]
        if busy:
            jobs = ", ".join(f"{r['kind']} {r['job_id'][:8]}… on {r['replica']}" for r in busy)
            raise ConflictError(f"{action} is refused while maintenance runs ({jobs})")
        _not_timed_out(cancelled, action)

    return gate


def run_experiment(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    metric: str | None,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    actor = require(handle, ctx, identity, "analyst", "run", name)
    reply = actions.spawn_run(
        handle,
        actor,
        name,
        metric,
        prefix=ctx.prefix,
        gate=_run_gate(handle, ctx, "run", cancelled),
    )
    return {**reply, "note": _JOB_NOTE}


def run_validate(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    metric: str | None,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    actor = require(handle, ctx, identity, "analyst", "validate", name)
    reply = actions.spawn_validate(
        handle,
        actor,
        name,
        metric,
        prefix=ctx.prefix,
        gate=_run_gate(handle, ctx, "validate", cancelled),
    )
    return {**reply, "note": _JOB_NOTE}


_JOB_NOTE = (
    "The job runs as a real `abk` process; poll get_job. Its `outcome` is the CLI's own "
    "per-experiment status — `locked` means it collided with another run and computed "
    "nothing, whatever its exit code; `no_result` means it said nothing about the experiment."
)


def _abandon_list(abandon_jobs: Sequence[str] | None) -> list[str]:
    if abandon_jobs is None:
        return []
    if isinstance(abandon_jobs, str) or not all(isinstance(j, str) for j in abandon_jobs):
        raise InvalidRequestError("abandon_jobs must be a list of job ids")
    return sorted(set(abandon_jobs))


def _blocking(store: PlatformStore, ignore: set[str]) -> tuple[list[dict], list[dict]]:
    active, stale = store.running_jobs()
    return [r for r in active if r["job_id"] not in ignore], stale


def _preview(
    handle: ProjectHandle,
    ctx: WriteContext,
    actor: Actor,
    action: str,
    name: str,
    abandon: list[str],
    preview_job: str | None,
) -> dict[str, Any]:
    params: dict[str, Any] = {"abandon": abandon}
    if preview_job is not None:
        params["preview_job"] = preview_job
    blocking, stale = _blocking(ctx.store(handle), {preview_job} if preview_job else set())
    token = ctx.confirmer.issue(
        action=action,
        project=handle.name,
        target=name,
        actor=actor.identity or "",
        params=params,
    )
    return {
        "confirm_token": token,
        "expires_in_seconds": ctx.confirmer.ttl_seconds,
        "abandon_jobs": abandon,
        "blocking_jobs": [_summary(r) for r in blocking if r["job_id"] not in abandon],
        "stale_jobs": [_summary(r) for r in stale],
    }


def _summary(record: dict[str, Any]) -> dict[str, Any]:
    return {
        k: record.get(k) for k in ("job_id", "kind", "experiment", "actor", "replica", "started_at")
    }


def _confirm_gate(
    handle: ProjectHandle,
    ctx: WriteContext,
    actor: Actor,
    action: str,
    name: str,
    token: str | None,
    cancelled: threading.Event | None,
) -> Callable[[], dict[str, Any]]:
    from abkit.control.confirm import token_digest

    def gate() -> dict[str, Any]:
        problem, params = ctx.confirmer.check(
            token or "",
            action=action,
            project=handle.name,
            target=name,
            actor=actor.identity or "",
        )
        if problem is not None or params is None:
            raise InvalidRequestError(problem or "the confirm token does not match this action")
        store = ctx.store(handle)
        digest = token_digest(token or "")
        if store.token_used(action, digest):
            raise InvalidRequestError(
                "this confirm token was already used — call the preview again"
            )
        abandon = set(params.get("abandon") or [])
        ignore = abandon | ({params["preview_job"]} if params.get("preview_job") else set())
        active, _stale = store.running_jobs()
        blocking = [r for r in active if r["job_id"] not in ignore]
        if blocking:
            jobs = ", ".join(f"{r['kind']} {r['job_id'][:8]}… on {r['replica']}" for r in blocking)
            raise ConflictError(
                f"{action} is refused while a job of this project runs ({jobs}) — if its "
                "replica is gone, preview again naming it in abandon_jobs"
            )
        _not_timed_out(cancelled, action)
        abandoned = [r["job_id"] for r in active if r["job_id"] in abandon]
        for record in active:
            if record["job_id"] in abandon:
                store.abandon(record, by=actor.identity or "")
        return {"confirm": digest, "abandoned": abandoned}

    return gate


def preview_unlock(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    abandon_jobs: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The experiment's locks as they stand (the read-only probe), and a token."""
    actor = require(handle, ctx, identity, "operator", "preview_unlock", name)
    abandon = _abandon_list(abandon_jobs)
    with actions._audited(handle, actor, "preview_unlock", name):  # noqa: SLF001
        handle.require_experiment(name)
        locks = {}
        with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
            for process_type in ("run", "validate"):
                row = slot.tables.check_lock(name, "pipeline", process_type, ignore_timeout=True)
                locks[process_type] = (
                    None
                    if row is None
                    else {
                        "locked_by": row.get("locked_by"),
                        "started_at": row.get("started_at"),
                        "timeout_seconds": row.get("timeout_seconds"),
                    }
                )
        preview = _preview(handle, ctx, actor, "unlock", name, abandon, None)
    return to_jsonable(
        {
            "experiment": name,
            "locks": locks,
            **preview,
            "note": (
                "unlock force-releases these locks. Do it only when the run that holds one "
                "is dead — releasing a live run's lock lets a second run start beside it. "
                "A blocking job whose replica is gone can be named in abandon_jobs (preview "
                "again with it); it is then closed as abandoned when you confirm."
            ),
        }
    )


def unlock(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    confirm_token: str | None,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    actor = require(handle, ctx, identity, "operator", "unlock", name)
    gate = _confirm_gate(handle, ctx, actor, "unlock", name, confirm_token, cancelled)
    return to_jsonable(actions.spawn_unlock(handle, actor, name, prefix=ctx.prefix, gate=gate))


def preview_clean(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    abandon_jobs: Sequence[str] | None = None,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    """Run ``abk clean`` as a dry run (its own job), and issue a token."""
    actor = require(handle, ctx, identity, "admin", "preview_clean", name)
    abandon = _abandon_list(abandon_jobs)

    def gate() -> None:
        _not_timed_out(cancelled, "preview_clean")

    reply = actions.spawn_clean_preview(handle, actor, name, prefix=ctx.prefix, gate=gate)
    preview = _preview(handle, ctx, actor, "clean", name, abandon, reply["job_id"])
    return to_jsonable(
        {
            **reply,
            **preview,
            "note": (
                "The job is `abk clean` WITHOUT --execute: its log (get_job) lists exactly "
                "what clean would prune. Wait for it to finish and read it before "
                "confirming (a replica runs one pipeline job at a time)."
            ),
        }
    )


def clean(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    confirm_token: str | None,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    actor = require(handle, ctx, identity, "admin", "clean", name)
    gate = _confirm_gate(handle, ctx, actor, "clean", name, confirm_token, cancelled)
    return to_jsonable(actions.spawn_clean(handle, actor, name, prefix=ctx.prefix, gate=gate))


# ── job reads: analysts and above (a record names who ran it, and its log can
#    quote SQL and warehouse errors) ──────────────────────────────────────────


def _reader(handle: ProjectHandle, ctx: WriteContext, identity: str | None, what: str) -> str:
    if identity is None or not identity.strip():
        raise ForbiddenError(f"{what} needs an identity: a job record names who ran it")
    who = identity.strip().lower()
    if not ctx.roles.allows(who, "analyst"):
        raise ForbiddenError(f"{what} needs the analyst role, which {who} does not have")
    return who


def _redact(handle: ProjectHandle, ctx: WriteContext, who: str, record: dict[str, Any]) -> dict:
    """A job's log and result errors can quote SQL and warehouse errors; they go
    to the person who ran it, an admin, or anyone when the door exposes errors."""
    if handle.errors_exposed or record.get("actor") == who or ctx.roles.allows(who, "admin"):
        return record
    out = dict(record)
    if out.get("log_tail"):
        out["log_tail"] = ["(withheld: the log can quote SQL; ask whoever ran the job)"]
    out["results"] = [
        {k: v for k, v in r.items() if k != "error"}
        | ({"error": "(withheld)"} if r.get("error") else {})
        for r in (out.get("results") or [])
    ] or out.get("results")
    return out


def get_job(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, job_id: str
) -> dict[str, Any]:
    """A job's record, from any replica; live state when this replica runs it."""
    who = _reader(handle, ctx, identity, "get_job")
    record = ctx.store(handle).get_job(job_id)
    live = handle.jobs.get(job_id)
    if record is None:
        raise NotFoundError(f"no job {job_id!r} in project {handle.name!r}")
    if live is not None:
        with live.lock:
            if record["status"] == "running":
                record = {
                    **record,
                    "status": live.status,
                    "log_tail": [
                        line for line in live.lines[-60:] if not line.startswith("::abk-result::")
                    ],
                }
    return to_jsonable(_redact(handle, ctx, who, record))


def list_jobs(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, limit: int = 20
) -> dict[str, Any]:
    who = _reader(handle, ctx, identity, "list_jobs")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise InvalidRequestError("limit must be an integer between 1 and 100")
    rows = [_redact(handle, ctx, who, r) for r in ctx.store(handle).list_jobs(limit)]
    for row in rows:
        row.pop("log_tail", None)
    return to_jsonable({"jobs": rows})


__all__ = [
    "WriteContext",
    "clean",
    "get_job",
    "list_jobs",
    "preview_clean",
    "preview_unlock",
    "require",
    "run_experiment",
    "run_validate",
    "unlock",
]

"""The hosted door's writes (m17 APP-5): role-checked, two-step, audited.

Each write is a real ``abk`` subprocess through :mod:`abkit.control.actions`
(the m11 launcher discipline): nothing here runs the pipeline, computes a
statistic or takes the pipeline lock — the child takes its own, as if typed.

**Who may.** A caller with no identity may only read; every write names the
role it needs (D5) and refuses anyone below it. A refusal at this gate is
audited as ``denied`` — the same one path every attempt takes
(``ProjectHandle.on_action``), so the log answers "who tried" as well as "who
did".

**Two steps for the destructive ones.** ``preview_unlock`` / ``preview_clean``
show what would happen and issue a confirm token bound to the action, project,
experiment, person and parameters; ``unlock`` / ``clean`` act only with a
matching, unexpired token (D3).

**Not while anything runs.** ``unlock`` and ``clean`` are refused while any
``_ab_jobs`` record of the project is ``running`` on ANY replica (D13) — the
CLI's ``_ab_tasks`` lock serializes ``run``/``validate`` across replicas, but
``abk clean`` takes no lock and ``abk unlock`` is the lock's own breaker. A
record stuck "running" past ``STALE_RUNNING_AFTER`` (its replica most likely
died) no longer blocks, and the reply names it. A terminal ``abk run`` started
outside the platform is invisible here — the documented residual race.
"""

from __future__ import annotations

from collections.abc import Sequence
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
)
from abkit.control.roles import Role
from abkit.control.serialize import to_jsonable

if TYPE_CHECKING:
    from abkit.control.confirm import Confirmer
    from abkit.control.platform import PlatformStore
    from abkit.control.project import ProjectHandle
    from abkit.control.roles import RoleBook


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


def _deny(handle: ProjectHandle, actor: Actor, action: str, target: str | None, why: str) -> None:
    actions._emit(  # noqa: SLF001 — the one audit path, shared with the actions module
        handle,
        actions.ActionEvent(
            actor=actor,
            action=action,
            project=handle.name,
            target=target,
            outcome="denied",
            error=why,
        ),
    )
    raise ForbiddenError(why)


def _refuse(
    handle: ProjectHandle, actor: Actor, action: str, target: str | None, error: Exception
) -> None:
    actions._emit(  # noqa: SLF001
        handle,
        actions.ActionEvent(
            actor=actor,
            action=action,
            project=handle.name,
            target=target,
            outcome="refused",
            error=str(error),
        ),
    )
    raise error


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
        _deny(
            handle,
            Actor(identity=None, via="mcp"),
            action,
            target,
            f"{action} needs an identity — the gateway sent none, and an anonymous "
            "caller may only read",
        )
    actor = Actor(identity=identity.strip(), via="mcp")
    if not ctx.roles.allows(actor.identity, role):
        _deny(
            handle,
            actor,
            action,
            target,
            f"{action} needs the {role} role, which {actor.identity} does not have",
        )
    return actor


# ── jobs ────────────────────────────────────────────────────────────────────


def run_experiment(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, name: str, metric: str | None
) -> dict[str, Any]:
    actor = require(handle, ctx, identity, "analyst", "run", name)
    reply = actions.spawn_run(handle, actor, name, metric, prefix=ctx.prefix)
    return {**reply, "note": _JOB_NOTE}


def run_validate(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, name: str, metric: str | None
) -> dict[str, Any]:
    actor = require(handle, ctx, identity, "analyst", "validate", name)
    reply = actions.spawn_validate(handle, actor, name, metric, prefix=ctx.prefix)
    return {**reply, "note": _JOB_NOTE}


_JOB_NOTE = (
    "The job runs as a real `abk` process; poll get_job. Its `outcome` is the CLI's own "
    "per-experiment status — `locked` means it collided with another run and computed "
    "nothing, whatever its exit code."
)


def _busy_guard(
    handle: ProjectHandle, ctx: WriteContext, actor: Actor, action: str, name: str
) -> list[dict]:
    """Refuse while any record of this project runs on any replica (D13)."""
    active, stale = ctx.store(handle).running_jobs()
    if active:
        jobs = ", ".join(f"{r['kind']} {r['job_id'][:8]}… on {r['replica']}" for r in active)
        _refuse(
            handle,
            actor,
            action,
            name,
            ConflictError(f"{action} is refused while a job of this project runs ({jobs})"),
        )
    return stale


def _check_token(
    handle: ProjectHandle,
    ctx: WriteContext,
    actor: Actor,
    action: str,
    name: str,
    token: str | None,
) -> None:
    problem = ctx.confirmer.check(
        token or "",
        action=action,
        project=handle.name,
        target=name,
        actor=actor.identity or "",
        params={},
    )
    if problem is not None:
        _refuse(handle, actor, action, name, InvalidRequestError(problem))


def preview_unlock(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, name: str
) -> dict[str, Any]:
    """The experiment's locks as they stand (the read-only probe), and a token."""
    actor = require(handle, ctx, identity, "operator", "preview_unlock", name)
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
        token = ctx.confirmer.issue(
            action="unlock",
            project=handle.name,
            target=name,
            actor=actor.identity or "",
            params={},
        )
    return to_jsonable(
        {
            "experiment": name,
            "locks": locks,
            "confirm_token": token,
            "expires_in_seconds": ctx.confirmer.ttl_seconds,
            "note": (
                "unlock force-releases these locks. Do it only when the run that holds one "
                "is dead — releasing a live run's lock lets a second run start beside it."
            ),
        }
    )


def unlock(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    confirm_token: str | None,
) -> dict[str, Any]:
    actor = require(handle, ctx, identity, "operator", "unlock", name)
    _check_token(handle, ctx, actor, "unlock", name, confirm_token)
    stale = _busy_guard(handle, ctx, actor, "unlock", name)
    reply = actions.spawn_unlock(handle, actor, name, prefix=ctx.prefix)
    return to_jsonable({**reply, "stale_running_jobs": [r["job_id"] for r in stale]})


def preview_clean(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, name: str
) -> dict[str, Any]:
    """Run ``abk clean`` as a dry run (its own job), and issue a token."""
    actor = require(handle, ctx, identity, "admin", "preview_clean", name)
    reply = actions.spawn_clean_preview(handle, actor, name, prefix=ctx.prefix)
    token = ctx.confirmer.issue(
        action="clean",
        project=handle.name,
        target=name,
        actor=actor.identity or "",
        params={},
    )
    return {
        **reply,
        "confirm_token": token,
        "expires_in_seconds": ctx.confirmer.ttl_seconds,
        "note": (
            "The job is `abk clean` WITHOUT --execute: its log (get_job) lists exactly the "
            "series clean would prune. Read it before confirming."
        ),
    }


def clean(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    confirm_token: str | None,
) -> dict[str, Any]:
    actor = require(handle, ctx, identity, "admin", "clean", name)
    _check_token(handle, ctx, actor, "clean", name, confirm_token)
    stale = _busy_guard(handle, ctx, actor, "clean", name)
    reply = actions.spawn_clean(handle, actor, name, prefix=ctx.prefix)
    return to_jsonable({**reply, "stale_running_jobs": [r["job_id"] for r in stale]})


# ── job reads (identified callers only: a record names its actor) ──────────


def get_job(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, job_id: str
) -> dict[str, Any]:
    """A job's record, from any replica; live state when this replica runs it."""
    if identity is None or not identity.strip():
        raise ForbiddenError("get_job needs an identity: a job record names who ran it")
    record = ctx.store(handle).get_job(job_id)
    if record is None:
        raise NotFoundError(f"no job {job_id!r} in project {handle.name!r}")
    live = handle.jobs.get(job_id)
    if live is not None:
        with live.lock:
            record = {
                **record,
                "status": live.status if record["status"] == "running" else record["status"],
                "log_tail": [
                    line for line in live.lines[-60:] if not line.startswith("::abk-result::")
                ],
            }
    return to_jsonable(record)


def list_jobs(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, limit: int = 20
) -> dict[str, Any]:
    if identity is None or not identity.strip():
        raise ForbiddenError("list_jobs needs an identity: a job record names who ran it")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise InvalidRequestError("limit must be an integer between 1 and 100")
    rows = ctx.store(handle).list_jobs(limit)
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

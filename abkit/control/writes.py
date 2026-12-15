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

import contextlib
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from abkit.control import actions
from abkit.control.actor import Actor, Via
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
    prefix of the ``abk`` a job runs, each project's store, and (APP-6) where
    experiment YAML changes land and what refreshes the checkout."""

    roles: RoleBook
    confirmer: Confirmer
    prefix: Sequence[str]
    stores: dict[str, PlatformStore]
    #: ``--config-writes``'s store (a ``proposals.ConfigStore``); ``None`` = off
    config_store: Any = None
    #: the server's ``checkout.CheckoutRefresher``
    refresher: Any = None
    #: the door every actor of this context came through. The hosted MCP door
    #: and the web share one context, each through its own copy
    #: (``dataclasses.replace(ctx, via="web")``): the audit must say which door
    #: a write came through, and the caller never gets to say it.
    via: Via = "mcp"

    def require_config_store(self) -> Any:
        if self.config_store is None:
            raise NotReadyError("config proposals are off on this server (--config-writes)")
        return self.config_store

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
        _emit(
            handle, Actor(identity=None, via=ctx.via), action, target, outcome="denied", error=why
        )
        raise ForbiddenError(why)
    actor = Actor(identity=identity.strip().lower(), via=ctx.via)
    if not ctx.roles.allows(actor.identity, role):
        why = f"{action} needs the {role} role, which {actor.identity} does not have"
        _emit(handle, actor, action, target, outcome="denied", error=why)
        raise ForbiddenError(why)
    return actor


def _steady(ctx: WriteContext, handle: ProjectHandle) -> Any:
    """Held across a job's gate and spawn: no checkout refresh merges in between
    (``CheckoutRefresher.spawn_guard``) — a job reads the project as it runs."""
    if ctx.refresher is None:
        return contextlib.nullcontext()
    return ctx.refresher.spawn_guard(handle)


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
    with _steady(ctx, handle):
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
    with _steady(ctx, handle):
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
    with _steady(ctx, handle):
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

    with _steady(ctx, handle):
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
    with _steady(ctx, handle):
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
    """A job's record, from any replica; its live log when this replica runs it.

    The STATUS is always the record's. The live job turns terminal on its pump
    thread BEFORE ``JobRecorder.on_finish`` writes the terminal record (outcome,
    results, returncode), so a live status overlaid on a "running" record read
    "done" with a null outcome in between — and a poller that stops at the first
    non-running status kept that half (the M17 exit gate's CI flake). A reader
    sees "running" until the terminal record lands, the same answer every other
    replica gives.
    """
    who = _reader(handle, ctx, identity, "get_job")
    record = ctx.store(handle).get_job(job_id)
    live = handle.jobs.get(job_id)
    if record is None:
        raise NotFoundError(f"no job {job_id!r} in project {handle.name!r}")
    if live is not None and record["status"] == "running":
        with live.lock:
            tail = [line for line in live.lines[-60:] if not line.startswith("::abk-result::")]
        record = {**record, "log_tail": tail}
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


def get_job_log(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    job_id: str,
    offset: int = 0,
) -> dict[str, Any]:
    """A job's log from *offset*, in the dashboard's snapshot shape (m17 APP-8).

    Live off this replica's registry when it runs the job — the same ABSOLUTE
    offsets the localhost drawer polls. A job another replica ran (or one this
    replica already forgot) answers with its RECORD's tail, all at once and
    flagged ``remote`` — a record keeps only the last lines and has no offsets
    of its own. The log can quote SQL, so the rules of :func:`get_job`
    apply: it goes to whoever ran the job, an admin, or a door exposing errors.
    """
    who = _reader(handle, ctx, identity, "get_job_log")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise InvalidRequestError("offset must be a non-negative integer")
    record = ctx.store(handle).get_job(job_id)
    if record is None:
        raise NotFoundError(f"no job {job_id!r} in project {handle.name!r}")
    live = handle.jobs.get(job_id)
    if live is not None:
        snapshot = handle.jobs.snapshot(live, offset)
        # the CLI's machine line is the platform's, not the reader's (get_job
        # and the record tail drop it too, so the drawer reads the same text
        # whichever replica answers)
        snapshot["lines"] = [
            line for line in snapshot["lines"] if not line.startswith("::abk-result::")
        ]
        snapshot["remote"] = False
        if record.get("status") == "running":
            # get_job's rule: the status is the record's. The drawer stops
            # polling at a terminal status, and the jobs list (records) would
            # still say "running" for a job the drawer called "done".
            snapshot["status"] = "running"
            snapshot["returncode"] = None
    else:
        tail = record.get("log_tail") or []
        snapshot = {
            "id": job_id,
            "kind": record.get("kind"),
            "label": record.get("label"),
            "experiment": record.get("experiment"),
            "status": record.get("status"),
            "returncode": record.get("returncode"),
            "url": None,
            # a record's tail is all there is: hand it over once, then nothing
            "next_offset": max(offset, len(tail)),
            "dropped": 0,
            "truncated": False,
            "lines": list(tail[offset:]) if offset < len(tail) else [],
            # not this replica's process: the drawer offers no Stop and says
            # it is showing the record's last lines
            "remote": True,
        }
    if not (handle.errors_exposed or record.get("actor") == who or ctx.roles.allows(who, "admin")):
        withheld = "(withheld: the log can quote SQL; ask whoever ran the job)"
        snapshot = {**snapshot, "lines": [withheld] if offset == 0 else []}
    return to_jsonable(snapshot)


def stop_job(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    job_id: str,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    """SIGTERM a job this replica runs (m17 APP-8).

    The person who started it may stop it; anyone else needs the operator role
    — the role that may also force a lock, which is what stopping someone's
    run amounts to. A job running on ANOTHER replica is refused with its name:
    the process is not here, and the record is not a handle on it. Every
    attempt is ONE audit row (``stop``), refusals included — an anonymous or
    role-less caller (``denied``, through :func:`require` like every other
    write; the APP-9 review), an unknown id and a call that already timed out.
    """
    who = require(handle, ctx, identity, "analyst", "stop", None).identity
    assert who is not None  # require() denied an anonymous caller
    record = ctx.store(handle).get_job(job_id)
    if record is None:
        with actions._audited(
            handle, Actor(identity=who, via=ctx.via), "stop", None
        ) as audit:  # noqa: SLF001
            audit["job_id"] = job_id
            raise NotFoundError(f"no job {job_id!r} in project {handle.name!r}")
    role: Role = "analyst" if record.get("actor") == who else "operator"
    actor = require(handle, ctx, who, role, "stop", record.get("experiment"))
    with actions._audited(handle, actor, "stop", record.get("experiment")) as audit:  # noqa: SLF001
        audit["job_id"] = job_id
        if handle.jobs.get(job_id) is None:
            if record.get("status") == "running":
                raise ConflictError(
                    f"job {job_id} runs on replica {record.get('replica')}, not this one — "
                    "stop it there"
                )
            raise InvalidRequestError(f"job {job_id} is not running")
        _not_timed_out(cancelled, "stop")
        if not handle.jobs.stop(job_id):
            raise InvalidRequestError(f"job {job_id} is not running")
        return {"ok": True}


#: the most audit rows one read returns
MAX_AUDIT_ROWS = 200


def list_audit(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, limit: int = 50
) -> dict[str, Any]:
    """The project's newest audit rows (m17 APP-8's audit view).

    Analysts and above, like the job list: both say who did what. An ``error``
    can quote SQL or a warehouse message, so it follows the job-log rule — the
    actor's own rows, an admin, or a door exposing errors.
    """
    who = _reader(handle, ctx, identity, "list_audit")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_AUDIT_ROWS:
        raise InvalidRequestError(f"limit must be an integer between 1 and {MAX_AUDIT_ROWS}")
    rows = ctx.store(handle).list_audit(limit)
    full = handle.errors_exposed or ctx.roles.allows(who, "admin")
    for row in rows:
        if row.get("error") and not full and row.get("actor") != who:
            row["error"] = "(withheld)"
    return to_jsonable({"project": handle.name, "events": rows})


def whoami(ctx: WriteContext | None, identity: str | None) -> dict[str, Any]:
    """The caller as the server sees them: identity and roles (m17 APP-8).

    What the web hides or shows is decided from this, and is a convenience
    only — every write checks its role again. A read-only server still names
    the role from the same environment lists (``writes`` says it grants
    nothing): before, it answered ``[]`` for everyone and the web labelled
    every analyst a reader.
    """
    from abkit.control.roles import RoleBook

    who = identity.strip().lower() if identity and identity.strip() else None
    roles: list[str] = []
    if who is not None:
        book = ctx.roles if ctx is not None else RoleBook.from_env()
        ladder: tuple[Role, ...] = ("analyst", "operator", "admin")
        roles = [r for r in ladder if book.allows(who, r)]
    return {
        "identity": who,
        "roles": roles,
        "writes": ctx is not None,
        "config_writes": None if ctx is None or ctx.config_store is None else ctx.config_store.mode,
        "checkout_refresh": ctx is not None and ctx.refresher is not None,
    }


# ── config proposals (APP-6) ────────────────────────────────────────────────


def get_experiment_source(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, name: str
) -> dict[str, Any]:
    """The YAML a change is written against, and its digest.

    Analysts and above: the file can carry the assignment SQL inline, and the
    person who may replace a file may read it (``--expose-sql`` governs the
    READ set, which this is not part of).
    """
    from abkit.control import proposals

    _reader(handle, ctx, identity, "get_experiment_source")
    store = ctx.require_config_store()
    return to_jsonable(
        {
            **proposals.current_source(handle, store, name),
            "note": (
                "Change it with propose_experiment_change, passing this `digest` as "
                "base_digest: a file changed in between is refused, never overwritten."
            ),
        }
    )


def list_proposals(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    limit: int = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    _reader(handle, ctx, identity, "list_proposals")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise InvalidRequestError("limit must be an integer between 1 and 100")
    if cursor is not None and not isinstance(cursor, str):
        raise InvalidRequestError("cursor must be the next_cursor of a previous page")
    store = ctx.require_config_store()
    return to_jsonable({"project": handle.name, **store.list_proposals(handle, limit, cursor)})


def _propose(
    handle: ProjectHandle,
    ctx: WriteContext,
    actor: Actor,
    action: str,
    target: str | None,
    plan: Callable[[Any], Any],
    cancelled: threading.Event | None,
) -> dict[str, Any]:
    """Plan → submit, as ONE audited action whatever the store does.

    A refusal's text loses the server's absolute project path (validation
    names files by it; the hosted door does not hand out server paths).

    Every SQL template the validation renders runs in a bounded child process
    (``bounded_renders``): the proposal's assignment SQL is a remote person's
    text, and the sandbox limits only what it can reach, not what it costs.
    """
    from abkit.control.proposals import redact_paths, strip_reply_paths
    from abkit.loaders.query_template import bounded_renders

    with (
        redact_paths(handle),
        bounded_renders(),
        actions._audited(handle, actor, action, target) as audit,  # noqa: SLF001
    ):
        store = ctx.require_config_store()
        audit["mode"] = store.mode
        change = plan(store)
        audit["target"] = change.experiment
        audit["summary"] = change.summary
        if change.renamed_to is not None and not ctx.roles.allows(actor.identity, "admin"):
            # A rename takes the experiment out of the selection and orphans its
            # history — what a delete does, and a delete needs the admin role.
            raise ForbiddenError(
                f"renaming {change.experiment} to {change.renamed_to} needs the admin role "
                "(its persisted history stays under the old name, as after a delete)"
            )
        _not_timed_out(cancelled, action)
        reply = store.submit(handle, change, actor, audit, cancelled=cancelled)
        return to_jsonable(strip_reply_paths(reply, [handle.project_root]))


def propose_experiment_change(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    yaml: str,
    base_digest: str,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    from abkit.control import proposals

    actor = require(handle, ctx, identity, "analyst", "propose_experiment_change", name)
    return _propose(
        handle,
        ctx,
        actor,
        "propose_experiment_change",
        name,
        lambda store: proposals.plan_change(handle, store, name, yaml, base_digest),
        cancelled,
    )


def propose_experiment_create(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    yaml: str,
    folder: str = "",
    assignment_query: str | None = None,
    assignment_query_file: str | None = None,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    from abkit.control import proposals

    actor = require(handle, ctx, identity, "analyst", "propose_experiment_create", None)
    return _propose(
        handle,
        ctx,
        actor,
        "propose_experiment_create",
        None,
        lambda store: proposals.plan_create(
            handle, store, yaml, folder, assignment_query, assignment_query_file
        ),
        cancelled,
    )


def preview_delete_experiment(
    handle: ProjectHandle, ctx: WriteContext, identity: str | None, name: str
) -> dict[str, Any]:
    """Step one of a delete: what goes and what stays, and a confirm token.

    The token carries the DIGEST of the file as previewed, so a file changed
    between the two steps is refused rather than deleted unseen.
    """
    from abkit.control import proposals

    actor = require(handle, ctx, identity, "admin", "preview_delete_experiment", name)
    with actions._audited(handle, actor, "preview_delete_experiment", name):  # noqa: SLF001
        store = ctx.require_config_store()
        source = proposals.current_source(handle, store, name)
        if source["digest"] is None:
            raise InvalidRequestError(
                f"{source['path']} is larger than {proposals.MAX_SOURCE_BYTES} bytes and "
                "cannot be shown in full — delete it in the repository instead"
            )
        token = ctx.confirmer.issue(
            action="propose_experiment_delete",
            project=handle.name,
            target=name,
            actor=actor.identity or "",
            params={"digest": source["digest"]},
        )
    return to_jsonable(
        {
            "experiment": name,
            "path": source["path"],
            "mode": store.mode,
            "digest": source["digest"],
            "confirm_token": token,
            "expires_in_seconds": ctx.confirmer.ttl_seconds,
            "note": (
                "Confirming removes the experiment's YAML ("
                + (
                    "applied at once: local mode archives it under .history/ first"
                    if store.mode == "local"
                    else "as a pull request someone must merge"
                )
                + "). Its persisted rows stay until `abk clean --orphaned-experiments` "
                "(clean) prunes them. A change to the file after this preview makes the "
                "token refuse."
            ),
        }
    )


def propose_experiment_delete(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    name: str,
    confirm_token: str | None,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    """Step two: delete with the token the preview issued (once, unexpired, yours).

    The token's digest becomes the delete's expected digest, so the file is
    removed only if it is still the text the preview showed.
    """
    from abkit.control import proposals
    from abkit.control.confirm import token_digest

    action = "propose_experiment_delete"
    actor = require(handle, ctx, identity, "admin", action, name)
    with (
        proposals.redact_paths(handle),
        actions._audited(handle, actor, action, name) as audit,  # noqa: SLF001
    ):
        store = ctx.require_config_store()
        audit["mode"] = store.mode
        problem, params = ctx.confirmer.check(
            confirm_token or "",
            action=action,
            project=handle.name,
            target=name,
            actor=actor.identity or "",
        )
        if problem is not None or params is None:
            raise InvalidRequestError(problem or "the confirm token does not match this action")
        used = token_digest(confirm_token or "")
        if ctx.store(handle).token_used(action, used):
            raise InvalidRequestError(
                "this confirm token was already used — call the preview again"
            )
        audit["confirm"] = used
        digest = params.get("digest")
        if not isinstance(digest, str) or not digest:
            raise InvalidRequestError("the confirm token carries no digest — preview again")
        change = proposals.plan_delete(handle, store, name, base_digest=digest)
        audit["summary"] = change.summary
        _not_timed_out(cancelled, action)
        reply = store.submit(handle, change, actor, audit, cancelled=cancelled)
        return to_jsonable(proposals.strip_reply_paths(reply, [handle.project_root]))


def refresh_project(
    handle: ProjectHandle,
    ctx: WriteContext,
    identity: str | None,
    cancelled: threading.Event | None = None,
) -> dict[str, Any]:
    """Fast-forward the project's checkout to its upstream and reload (D15)."""
    actor = require(handle, ctx, identity, "analyst", "refresh_project", None)
    with actions._audited(handle, actor, "refresh_project", None) as audit:  # noqa: SLF001
        if ctx.refresher is None:
            raise NotReadyError("this server has no checkout refresher")
        _not_timed_out(cancelled, "refresh_project")
        result = ctx.refresher.refresh(handle, actor=actor)
        audit.update(before=result["before"], after=result["after"], moved=result["moved"])
        from abkit.control.proposals import strip_reply_paths

        roots = [h.project_root for h in ctx.refresher.registry.handles]
        return to_jsonable(strip_reply_paths(result, roots))


__all__ = [
    "WriteContext",
    "clean",
    "get_experiment_source",
    "get_job",
    "get_job_log",
    "list_audit",
    "list_jobs",
    "list_proposals",
    "preview_clean",
    "preview_delete_experiment",
    "preview_unlock",
    "propose_experiment_change",
    "propose_experiment_create",
    "propose_experiment_delete",
    "refresh_project",
    "require",
    "run_experiment",
    "run_validate",
    "stop_job",
    "unlock",
    "whoami",
]

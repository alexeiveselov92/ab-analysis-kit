"""The mutations (m17 APP-1): every one takes an :class:`~abkit.control.actor.Actor`.

Two kinds, and neither computes a statistic or takes the pipeline lock (the
m11 launcher discipline, m17 §0.2 point 2):

* **Jobs** — run / unlock / clean / explore / stop. Each spawns (or stops) a
  real ``abk`` subprocess through abkit's own registry, ``tuning/jobs.py``, with
  the argv of :mod:`abkit.control.commands`. The one process that locks
  anything is the child, in its own OS process, exactly as if typed.
* **Config edits** — save / create / delete an experiment YAML through
  ``tuning/config_files.py`` (validate both levels → archive verbatim → atomic
  write), then re-resolve the selection. The file is the operator's own
  declaration, not a result, so no number derives from it.

**Every attempt is an** :class:`ActionEvent` through ``ProjectHandle.on_action``
— a success (``ok``), an expected refusal (``refused``, any
:class:`~abkit.control.errors.ControlError`) and an unexpected failure
(``error``) alike, so APP-5's audit log has one path and never a second one
for failures. Nothing listens yet. The event is emitted AFTER the outcome is
known, and a sink that raises is swallowed: by then the job exists or the file
is written, and answering the caller with the sink's error would hide a
``job_id`` it needs (its retry would then meet a ``ConflictError``). Making the
sink durable and loud is APP-5's job. Reload is not an action: it writes
nothing.

The reply shapes and every refusal message are the dashboard's own, byte for
byte. The dashboard's tests pin them, and they are now this layer's contract.
The door-specific phrases come from ``handle.wording``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from abkit.control import commands
from abkit.control.actor import Actor
from abkit.control.errors import (
    ConflictError,
    ControlError,
    ForbiddenError,
    InvalidRequestError,
    NotFoundError,
    UnavailableError,
)
from abkit.control.serialize import relative

if TYPE_CHECKING:
    from abkit.config.experiment_config import ExperimentConfig
    from abkit.control.project import ProjectHandle
    from abkit.tuning.config_files import ConfigWrite
    from abkit.tuning.jobs import Job

#: ``denied`` is a caller the door would not let act at all — no identity, or
#: not the role (m17 APP-5); ``refused`` is the layer's own refusal of an action
#: the caller was allowed to attempt.
Outcome = Literal["ok", "refused", "denied", "error"]


@dataclass(frozen=True)
class ActionEvent:
    """One action attempt, for an audit sink (APP-5).

    ``target`` is the experiment the action named (for a create, the name the
    new file declares, once known). ``error`` is the refusal or failure
    message, ``None`` on success. ``detail`` carries what the action produced
    (a ``job_id``, a rename) as far as it got.
    """

    actor: Actor
    action: str
    project: str
    target: str | None
    outcome: Outcome
    error: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@contextmanager
def _audited(
    handle: ProjectHandle, actor: Actor, action: str, target: str | None
) -> Iterator[dict[str, Any]]:
    """Run one action body and emit exactly one :class:`ActionEvent` for it.

    The body fills the yielded dict with what it produced; a ``target`` key
    there overrides the one named up front.
    """
    detail: dict[str, Any] = {}
    outcome: Outcome = "ok"
    error: str | None = None
    try:
        yield detail
    except ForbiddenError as exc:
        # a role the caller lacks, found mid-action (a rename needs admin):
        # the APP-5 vocabulary calls that a denial, not a refusal
        outcome, error = "denied", str(exc)
        raise
    except ControlError as exc:
        outcome, error = "refused", str(exc)
        raise
    except BaseException as exc:
        outcome, error = "error", f"{type(exc).__name__}: {exc}"
        raise
    finally:
        _emit(
            handle,
            ActionEvent(
                actor=actor,
                action=action,
                project=handle.name,
                target=detail.pop("target", target),
                outcome=outcome,
                error=error,
                detail=detail,
            ),
        )


def _emit(handle: ProjectHandle, event: ActionEvent) -> None:
    if handle.on_action is None:
        return
    try:
        handle.on_action(event)
    except Exception:  # noqa: BLE001 — the action already happened (module docstring)
        pass


# ── jobs ────────────────────────────────────────────────────────────────────


def spawn_run(
    handle: ProjectHandle,
    actor: Actor,
    name: str,
    metric: str | None,
    *,
    prefix: Sequence[str],
    gate: Callable[[], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """``abk run`` on one experiment, or on ONE of its metrics.

    *metric* is checked with ``ExperimentConfig.declares_metric``, the predicate
    ``abk run --metric``'s own selection narrowing uses (m11 DASH-4a), so this
    refusal and the CLI's idea of a valid target cannot drift.
    """
    with _audited(handle, actor, "run", name) as audit:
        audit["metric"] = metric
        experiment_path, experiment = handle.require_experiment(name)
        if metric is not None and not experiment.declares_metric(metric):
            declared = ", ".join(comparison.metric for comparison in experiment.comparisons)
            raise InvalidRequestError(
                f"'{metric}' is not a configured comparison of "
                f"'{experiment.name}' (have: {declared})"
            )
        argv = commands.run_argv(
            select=_selector(handle, experiment_path, experiment),
            metric=metric,
            profile=handle.profile_name,
            prefix=prefix,
        )
        job = _spawn_pipeline(handle, "run", argv, experiment.name, prefix, actor, gate, audit)
        audit["job_id"] = job.id
        return {"job_id": job.id}


def spawn_validate(
    handle: ProjectHandle,
    actor: Actor,
    name: str,
    metric: str | None,
    *,
    prefix: Sequence[str],
    gate: Callable[[], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """``abk validate`` on one experiment, or on ONE of its metrics (m17 APP-5).

    The A/A matrix takes its OWN lock in the child (``process_type='validate'``),
    exactly as typed; nothing here takes one.
    """
    with _audited(handle, actor, "validate", name) as audit:
        audit["metric"] = metric
        experiment_path, experiment = handle.require_experiment(name)
        if metric is not None and not experiment.declares_metric(metric):
            declared = ", ".join(comparison.metric for comparison in experiment.comparisons)
            raise InvalidRequestError(
                f"'{metric}' is not a configured comparison of "
                f"'{experiment.name}' (have: {declared})"
            )
        argv = commands.validate_argv(
            select=_selector(handle, experiment_path, experiment),
            metric=metric,
            profile=handle.profile_name,
            prefix=prefix,
        )
        job = _spawn_pipeline(handle, "validate", argv, experiment.name, prefix, actor, gate, audit)
        audit["job_id"] = job.id
        return {"job_id": job.id}


def spawn_clean_preview(
    handle: ProjectHandle,
    actor: Actor,
    name: str,
    *,
    prefix: Sequence[str],
    gate: Callable[[], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """``abk clean`` WITHOUT ``--execute`` — the CLI's own dry run (m17 APP-5).

    The preview half of the two-step clean: what the job prints is exactly
    what ``clean`` would prune, because it is the same command.
    """
    return _spawn_simple(
        handle,
        actor,
        name,
        "clean",
        commands.clean_preview_argv,
        prefix,
        action="preview_clean",
        gate=gate,
    )


def spawn_unlock(
    handle: ProjectHandle,
    actor: Actor,
    name: str,
    *,
    prefix: Sequence[str],
    gate: Callable[[], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """``abk unlock`` on one experiment."""
    return _spawn_simple(handle, actor, name, "unlock", commands.unlock_argv, prefix, gate=gate)


def spawn_clean(
    handle: ProjectHandle,
    actor: Actor,
    name: str,
    *,
    prefix: Sequence[str],
    gate: Callable[[], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """``abk clean --execute`` on one experiment (the door owns the confirmation)."""
    return _spawn_simple(handle, actor, name, "clean", commands.clean_argv, prefix, gate=gate)


def _spawn_simple(
    handle: ProjectHandle,
    actor: Actor,
    name: str,
    kind: str,
    build_argv: Callable[..., list[str]],
    prefix: Sequence[str],
    *,
    action: str | None = None,
    gate: Callable[[], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    with _audited(handle, actor, action or kind, name) as audit:
        experiment_path, experiment = handle.require_experiment(name)
        argv = build_argv(
            select=_selector(handle, experiment_path, experiment),
            profile=handle.profile_name,
            prefix=prefix,
        )
        job = _spawn_pipeline(handle, kind, argv, experiment.name, prefix, actor, gate, audit)
        audit["job_id"] = job.id
        return {"job_id": job.id}


def _selector(handle: ProjectHandle, experiment_path: Path, experiment: ExperimentConfig) -> str:
    return commands.verified_selector(
        handle.project_root,
        (experiment_path, experiment),
        stale_hint=handle.wording.stale_selection,
    )


def _spawn_pipeline(
    handle: ProjectHandle,
    kind: str,
    argv: list[str],
    experiment: str,
    prefix: Sequence[str],
    actor: Actor | None = None,
    gate: Callable[[], dict[str, Any] | None] | None = None,
    audit: dict[str, Any] | None = None,
) -> Job:
    """Spawn a one-at-a-time job, or refuse with a :class:`ConflictError`.

    *gate* (the hosted door's, m17 APP-5) runs immediately before the spawn and
    INSIDE the caller's audit: it may refuse (a ``ControlError``, audited
    ``refused``) or fail (audited ``error``), and what it returns is added to
    the audit row's detail.

    ``spawn_pipeline`` decides that atomically, so an advisory busy chip a
    client polls can be stale without letting two runs start. A registry that
    is shutting down raises :class:`UnavailableError` (503): ``None`` means
    busy, which a teardown is not.

    "One at a time" holds per JobManager — per handle, per process. Across
    replicas it holds for ``run``/``validate`` only through the CLI's own
    ``_ab_tasks`` lock (m17 D13; the cross-replica refusal for clean/unlock is
    APP-5's).
    """
    from abkit.tuning.jobs import JobManagerClosed

    if gate is not None:
        extra = gate()
        if extra and audit is not None:
            audit.update(extra)
    try:
        job = handle.jobs.spawn_pipeline(
            kind,
            commands.label_for(argv, prefix),
            argv,
            cwd=handle.project_root,
            env=commands.subprocess_env(),
            experiment=experiment,
            meta={"actor": actor.identity, "via": actor.via} if actor is not None else None,
        )
    except JobManagerClosed as exc:
        raise UnavailableError(str(exc)) from exc
    if job is None:
        raise ConflictError("a pipeline job is already running")
    return job


def spawn_explore(
    handle: ProjectHandle,
    actor: Actor,
    name: str,
    *,
    prefix: Sequence[str],
    url_timeout: float,
    dedup_wait: float,
) -> dict[str, Any]:
    """Spawn an ``abk explore`` cockpit and return its URL.

    Not a pipeline job: two cockpits on DIFFERENT experiments are fine (explore
    takes no pipeline lock), so this is deduped per experiment instead of gated
    one-at-a-time — atomically, through ``JobManager.spawn_deduped``, because a
    double-click would otherwise start two sessions on one experiment and each
    Apply would write the YAML from its own snapshot.

    A second call for a live cockpit answers with the SAME job and URL. If the
    URL has not been printed yet it waits for it too, on a SHORTER budget
    (*dedup_wait*), because every waiter holds a request thread and repeat calls
    all land on the one deduped job. The event says which (``created``).

    When no URL arrives, only a job THIS call spawned is stopped: the other
    caller's session may simply be slower than our deadline. The refusal says
    which of three things happened — the child exited without serving, our
    deadline lapsed, or someone else's cockpit is still starting — and carries
    the child's last lines, which is where "no computed results yet — run
    `abk run` first" shows up.
    """
    from abkit.tuning.jobs import JobManagerClosed

    with _audited(handle, actor, "explore", name) as audit:
        experiment_path, experiment = handle.require_experiment(name)
        argv = commands.explore_argv(
            select=_selector(handle, experiment_path, experiment),
            profile=handle.profile_name,
            prefix=prefix,
        )
        try:
            job, created = handle.jobs.spawn_deduped(
                "explore",
                commands.label_for(argv, prefix),
                argv,
                cwd=handle.project_root,
                env=commands.subprocess_env(),
                experiment=experiment.name,
            )
        except JobManagerClosed as exc:
            raise UnavailableError(str(exc)) from exc
        audit.update(job_id=job.id, created=created)
        url = handle.jobs.url_for(job)
        if url is None:
            budget = url_timeout if created else min(url_timeout, dedup_wait)
            line = handle.jobs.wait_for_line(
                job, lambda text: commands.explore_url(text) is not None, budget
            )
            url = None if line is None else commands.explore_url(line)
        if url is None:
            # Snapshot BEFORE the stop, or the stop's own status change races
            # the message: the wait ends for two different reasons and only the
            # job knows which. Inferring it from `created` would tell a second
            # caller that a dead cockpit "is still starting".
            snapshot = handle.jobs.snapshot(job, 0)
            if created:
                handle.jobs.stop(job.id)
            if snapshot["status"] != "running":
                what = f"exited without serving ({snapshot['status']})"
            elif created:
                what = "did not start in time"
            else:
                what = "is still starting (another tab launched it)"
            tail = "\n".join(snapshot["lines"][-20:])
            raise InvalidRequestError(
                f"the explore cockpit for {experiment.name} {what} — output:\n{tail}"
            )
        handle.jobs.set_url(job, url)
        return {"job_id": job.id, "url": url}


def stop_job(handle: ProjectHandle, actor: Actor, job_id: str) -> dict[str, Any]:
    """SIGTERM a job now, SIGKILL after the grace.

    Unknown id is a :class:`NotFoundError`; a job that is no longer running is
    a 400. Conflating the two reads as "your id is wrong" for a job that simply
    finished a moment earlier.
    """
    job = handle.jobs.get(job_id)
    with _audited(handle, actor, "stop", None if job is None else job.experiment) as audit:
        audit["job_id"] = job_id
        if job is None:
            raise NotFoundError(f"unknown job: {job_id}")
        if not handle.jobs.stop(job_id):
            raise InvalidRequestError(f"job {job_id} is not running")
        return {"ok": True}


# ── config edits ────────────────────────────────────────────────────────────


def save_experiment(
    handle: ProjectHandle,
    actor: Actor,
    name: str,
    text: str,
    *,
    digest: str | None,
    force: bool,
    max_bytes: int,
) -> dict[str, Any]:
    """Overwrite one experiment's YAML with *text*, verbatim (audited ``save``).

    The body is :func:`apply_save`.
    """
    with _audited(handle, actor, "save", name) as audit:
        return apply_save(
            handle, name, text, digest=digest, force=force, max_bytes=max_bytes, audit=audit
        )


def apply_save(
    handle: ProjectHandle,
    name: str,
    text: str,
    *,
    digest: str | None,
    force: bool,
    max_bytes: int,
    audit: dict[str, Any],
) -> dict[str, Any]:
    """The save itself, UN-audited: the caller holds the audit (``audit``).

    ``config_files`` validates it (level 1 + the §8 matrix), archives the
    previous bytes and writes atomically. Two refusals precede the write and
    neither is the file system's: a job running on this experiment
    (:func:`_refuse_if_busy`), and a *digest* that no longer matches disk.
    *max_bytes* is the door's transport cap (:func:`_refuse_truncated`).

    Public so a second caller with its OWN audited action — a ``local``-mode
    proposal (m17 APP-6) — writes one audit row, not two.
    """
    from abkit.tuning import config_files

    experiment_path, experiment = handle.require_experiment(name)
    _refuse_if_busy(handle, experiment.name)
    _refuse_truncated(experiment_path, max_bytes)
    written = _edit(
        handle,
        f"write {experiment.name}'s config",
        lambda: config_files.update_experiment_file(
            project_root=handle.project_root,
            project=handle.project,
            path=experiment_path,
            text=text,
            expected_digest=digest,
            force=force,
        ),
    )
    reply = _write_reply(handle, written)
    if written.renamed_from is not None:
        audit["renamed_to"] = written.config.name
        reply["warnings"] = [
            *reply["warnings"],
            f"the experiment was renamed {written.renamed_from} → "
            f"{written.config.name}: its persisted rows are still keyed by the OLD "
            "name, so the new one starts with no history (`abk clean "
            "--orphaned-experiments` prunes the old rows)",
        ]
    if force:
        audit["forced"] = True
    return reply


def create_experiment(
    handle: ProjectHandle, actor: Actor, text: str, *, folder: str, force: bool
) -> dict[str, Any]:
    """Write a new experiment YAML (audited ``create``); the body is :func:`apply_create`."""
    with _audited(handle, actor, "create", None) as audit:
        return apply_create(handle, text, folder=folder, force=force, audit=audit)


def apply_create(
    handle: ProjectHandle, text: str, *, folder: str, force: bool, audit: dict[str, Any]
) -> dict[str, Any]:
    """The create itself, UN-audited (file name from the config's own ``name:``).

    Nothing is looked up in the served index — that is the point of a create —
    so the uniqueness check that stands in for it covers the WHOLE project, not
    the served selection.
    """
    from abkit.tuning import config_files

    written = _edit(
        handle,
        "create a config",
        lambda: config_files.create_experiment_file(
            project_root=handle.project_root,
            project=handle.project,
            text=text,
            folder=folder,
            force=force,
        ),
    )
    audit["target"] = written.config.name
    reply = _write_reply(handle, written)
    if handle.experiment_entry(written.config.name) is None:
        # Created, but outside this handle's selection: it will not appear
        # in the list, and a silent absence reads as a failed create.
        reply["warnings"] = [
            *reply["warnings"],
            f"{written.config.name} was created but is outside this "
            f"{handle.wording.scope}, so it is not in the list — "
            f"{handle.wording.widen_selection}",
        ]
        reply["in_selection"] = False
    return reply


def delete_experiment(
    handle: ProjectHandle, actor: Actor, name: str, *, digest: str | None
) -> dict[str, Any]:
    """Archive one experiment's YAML, then remove it (audited ``delete``).

    The body is :func:`apply_delete`.
    """
    with _audited(handle, actor, "delete", name):
        return apply_delete(handle, name, digest=digest)


def apply_delete(handle: ProjectHandle, name: str, *, digest: str | None) -> dict[str, Any]:
    """The delete itself, UN-audited.

    Only the file goes. The experiment's rows stay in ``_ab_results`` /
    ``_ab_unit_state`` until ``abk clean --orphaned-experiments`` prunes them,
    and the reply says so: a delete that quietly stranded a warehouse series
    would be the silent half of a destructive action.
    """
    from abkit.control.queries import selection_entries
    from abkit.tuning import config_files

    experiment_path, experiment = handle.require_experiment(name)
    _refuse_if_busy(handle, experiment.name)
    archived = _edit(
        handle,
        f"delete {experiment.name}'s config",
        lambda: config_files.delete_experiment_file(
            project_root=handle.project_root,
            project=handle.project,
            path=experiment_path,
            expected_digest=digest,
        ),
    )
    warnings = handle.reload()
    return {
        "name": experiment.name,
        "path": relative(experiment_path, handle.project_root),
        "archived": relative(archived, handle.project_root),
        "warnings": [
            *warnings,
            f"the YAML is gone, but {experiment.name}'s persisted rows are not — "
            "run `abk clean --orphaned-experiments` to prune them",
        ],
        "experiments": selection_entries(handle),
    }


def reload_selection(handle: ProjectHandle, actor: Actor) -> dict[str, Any]:
    """Re-read the project's configs from disk.

    The manual form of what every editor action does implicitly: an experiment
    added, edited or removed OUTSIDE this door (an editor, a ``git pull``, an
    ``abk explore`` Apply) reaches the selection without a restart. Not
    audited as an action: it writes nothing. *actor* is taken anyway so every
    entry in this module has one signature shape.
    """
    from abkit.control.queries import selection

    warnings = handle.reload()
    reply = selection(handle)
    reply["warnings"] = warnings
    return reply


def _edit(handle: ProjectHandle, what: str, action: Callable[[], Any]) -> Any:
    """Run one editor mutation: serialized, and with honest failures.

    **The lock.** ``update_experiment_file`` checks the digest, then spends the
    whole two-level validation (25–180 ms measured) before its ``os.replace`` —
    a check-then-act wide enough that two tabs saving the same file both
    answered 200 with one edit surviving. Serializing the seam closes it; it is
    a process-local mutex, not the pipeline lock.

    **The refusals.** ``config_files`` refuses an invalid or stale config with a
    plain ``ValueError``. It is an expected failure, so it is re-raised as an
    :class:`InvalidRequestError` with the message unchanged, and every door
    reports it as the caller's fault rather than the server's.

    **The message.** A door's generic ``OSError`` branch may say "could not
    start a subprocess", which is true of a job and a lie here — a full disk or
    a read-only ``experiments/`` would be reported as a spawn failure. A
    server-side ``OSError`` stays unexpected (a ``RuntimeError``).
    """
    # The hosted handle never waits (APP-4's `pool_wait`): a second change while
    # one validates is refused at once. Queuing them would hold a request
    # thread per waiter, and a burst of proposals would exhaust the door.
    if not handle.editor_lock.acquire(blocking=handle.pool_wait):
        raise ConflictError(
            f"another change to project {handle.name!r} is being applied — retry in a moment"
        )
    try:
        try:
            return action()
        except ControlError:
            raise
        except ValueError as exc:
            raise InvalidRequestError(str(exc)) from exc
        except OSError as exc:
            raise RuntimeError(
                f"could not {what} under {handle.project_root}: {type(exc).__name__}: {exc}"
            ) from exc
    finally:
        handle.editor_lock.release()


def _refuse_truncated(path: Path, max_bytes: int) -> None:
    """Refuse to write over a file the read could only show in part.

    :func:`~abkit.control.queries.experiment_source` reports ``editable: false``
    past the door's cap, and a client may hide Save — but the layer has to
    enforce it too, or a request that skips the client (or omits ``digest``,
    which is optional) replaces an 800 kB file with the 512 kB prefix it was
    shown.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return  # the write itself will report it, with the right message
    if size > max_bytes:
        raise InvalidRequestError(
            f"{path.name} is {size} bytes, larger than the {max_bytes}-byte "
            "editing cap — this page could only show a prefix of it, and saving "
            "that back would drop the rest; edit it in your editor"
        )


def _refuse_if_busy(handle: ProjectHandle, experiment: str) -> None:
    """Refuse to edit an experiment this handle is currently running.

    Not a lock — a lock is exactly what this layer may not take. It is the
    narrow, honest check a launcher CAN make: it knows the jobs it spawned
    itself. A running ``abk run`` has already read the config it is executing
    (a save would land in a file whose results were computed from the previous
    text), and a live ``abk explore`` will write its OWN merged document on
    Apply, discarding whatever was saved here.

    A job started from a terminal is invisible to this check — said plainly
    rather than papered over; the digest catches the explore half of that after
    the fact, and refuses the save instead of losing it.
    """
    from abkit.tuning.jobs import JOB_KINDS

    for kind in sorted(JOB_KINDS):
        job = handle.jobs.running_job_for(kind, experiment)
        if job is not None:
            raise ConflictError(
                f"{experiment} has a running '{kind}' job ({job.label}) — stop it "
                "before editing the config it is using, or the two will disagree "
                "about what ran"
            )


def _write_reply(handle: ProjectHandle, written: ConfigWrite) -> dict[str, Any]:
    """The common save/create reply: what landed, plus the refreshed selection.

    The reload runs HERE, between the write and the reply, so a client never
    has to poll to find out whether the experiment it just edited still exists.
    """
    from abkit.control.queries import selection_entries

    reload_warnings = handle.reload()
    return {
        "name": written.config.name,
        "path": relative(written.path, handle.project_root),
        "archived": (
            None if written.archived is None else relative(written.archived, handle.project_root)
        ),
        # The bytes THIS write produced — never a re-read (`ConfigWrite.digest`
        # says why): a re-read would hand this editor a token certifying some
        # other writer's text, and its next save would then pass the digest
        # check while clobbering that writer.
        "digest": written.digest,
        "renamed_from": written.renamed_from,
        "in_selection": handle.experiment_entry(written.config.name) is not None,
        "warnings": [*written.warnings, *reload_warnings],
        "experiments": selection_entries(handle),
    }

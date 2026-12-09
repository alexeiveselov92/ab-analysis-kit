"""The reads (m17 APP-1): what a door may ask a project, in one place.

Each query wraps one existing library seam, never a computation of its own
(m17 §0.2 point 2):
- an experiment's row is ``tuning/overview.build_experiment_row_safe``, whose
  verdict is ``readout.evaluate()``'s;
- its report is ``reporting.build_report_payload``;
- a job is a ``tuning/jobs.JobManager`` snapshot.
This module imports nothing from ``abkit.stats`` and nothing from
``abkit.cli`` (AST gate: ``tests/control/test_control_gates.py``).

Every database read runs inside ``handle.require_pool().checkout()``. For the
dashboard that pool is one pair under its ``db_lock``, so a slow report render
still queues the row fills behind it rather than sharing one connection.

The shapes are the dashboard's own replies, byte for byte. The ISO-timestamped
agent shapes arrive with the read tools in APP-3.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from abkit.control.errors import InvalidRequestError, NotFoundError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from abkit.config.experiment_config import ExperimentConfig
    from abkit.config.metric_config import MetricConfig
    from abkit.control.project import ProjectHandle
    from abkit.database.manager import BaseDatabaseManager

#: A job-log offset: a non-negative integer of at most 15 digits. Bounded
#: because ``int()`` refuses more than 4300 digits with a ``ValueError``
#: nothing here would expect.
_OFFSET_RE = re.compile(r"^\d{1,15}$")


def experiment_row(handle: ProjectHandle, name: str, window_preset: str) -> dict[str, Any]:
    """One experiment's overview row (m11 DASH-2), its verdict ``evaluate()``'s.

    The window preset is validated BEFORE a connection is checked out: a
    request-level mistake must not queue behind a slow read. Raises
    :class:`InvalidRequestError` for a bad preset (``UnknownWindowPreset``'s
    message, unchanged) and :class:`NotFoundError` for an experiment the handle
    does not serve.
    """
    from abkit.tuning.overview import (
        UnknownWindowPreset,
        build_experiment_row_safe,
        validate_window_preset,
    )

    try:
        validate_window_preset(window_preset)
    except UnknownWindowPreset as exc:
        raise InvalidRequestError(str(exc)) from exc
    entry = handle.experiment_entry(name)
    if entry is None:
        raise NotFoundError(f"unknown experiment: {name}")
    experiment_path, experiment = entry
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        return build_experiment_row_safe(
            project_root=handle.project_root,
            experiment_path=experiment_path,
            experiment=experiment,
            project=handle.project,
            tables=slot.tables,
            window_preset=window_preset,
        )


def selection_entries(handle: ProjectHandle) -> list[dict[str, Any]]:
    """The served selection in the dashboard boot payload's own shape.

    The SAME builder the boot page bakes, so a list refreshed after an edit and
    a list rendered at boot cannot describe an experiment differently.
    """
    from abkit.tuning.overview import build_overview_boot_entries

    return build_overview_boot_entries(
        handle.project_root, handle.served_experiments(), project=handle.project
    )


def selection(handle: ProjectHandle) -> dict[str, Any]:
    """``{experiments, generated_at, warnings}`` — the refreshable half of boot."""
    from abkit.tuning.payload import _ms
    from abkit.utils.datetime_utils import now_utc_naive

    return {
        "experiments": selection_entries(handle),
        "generated_at": _ms(now_utc_naive()),
        "warnings": [],
    }


def board(handle: ProjectHandle) -> dict[str, Any]:
    """The hosted web's boot payload for one project (m17 APP-8).

    The localhost dashboard's own ``_boot_payload`` shape, metadata only,
    fetched rather than baked: the hosted page is one shell for every project.
    ``project`` is the SERVED name (the registry key the API addresses), which
    two projects with the same ``name:`` in their ``abkit_project.yml`` need.
    """
    from abkit import __version__
    from abkit.tuning.dashboard_server import DEFAULT_WINDOW_PRESET, window_preset_order

    return {
        "project": handle.name,
        "profile": handle.profile_name,
        "version": __version__,
        "initial_window": DEFAULT_WINDOW_PRESET,
        "window_presets": window_preset_order(),
        **selection(handle),
    }


def list_jobs(handle: ProjectHandle) -> dict[str, Any]:
    """Every job this handle spawned, plus the advisory pipeline-busy flag.

    Two registry reads, so the flag can disagree with the list it ships with by
    one job that finished in between. Deliberate: the alternative re-derives
    ``pipeline_active``'s rule over the snapshots, which is the exact divergence
    DASH-1's validated vocabulary exists to prevent. The flag only drives an
    advisory chip that is re-polled; the authoritative gate is
    ``spawn_pipeline``'s atomic check.
    """
    return {"jobs": handle.jobs.list_snapshots(), "pipeline_active": handle.jobs.pipeline_active()}


def job_snapshot(handle: ProjectHandle, job_id: str, raw_offset: str) -> dict[str, Any]:
    """One job's poll reply from *raw_offset*, an ABSOLUTE line index.

    A non-numeric offset is a 400 rather than detectkit's silent fallback to 0:
    silently rewinding a log to the top of the buffer is the kind of "works,
    wrongly" the repo prefers loud.
    """
    if not _OFFSET_RE.match(raw_offset):
        raise InvalidRequestError(
            f"offset must be a non-negative integer of ≤15 digits, got {raw_offset!r}"
        )
    job = handle.jobs.get(job_id)
    if job is None:
        raise NotFoundError(f"unknown job: {job_id}")
    return handle.jobs.snapshot(job, int(raw_offset))


def experiment_source(handle: ProjectHandle, name: str, *, max_bytes: int) -> dict[str, Any]:
    """One experiment's raw YAML, plus the digest an editor saves against.

    No DB, no config parse: the text on disk as the operator would see it.
    The experiment is addressed by NAME and its path comes from the served
    index, so no caller-supplied string ever reaches the filesystem.

    *max_bytes* is the door's transport cap. A file over it is returned
    truncated with ``digest: null`` and ``editable: false``. A digest over a
    prefix would let a save write the prefix back and drop the tail, which is
    exactly the silent data loss the digest exists to prevent.

    A file that disappeared since the selection was resolved is a
    :class:`NotFoundError`. A permission or I/O failure propagates: "not found"
    would be a wrong diagnosis, and there is nothing to degrade to.
    """
    from abkit.tuning import config_files
    from abkit.tuning.overview import experiments_base_dir, resolve_experiment_location

    entry = handle.experiment_entry(name)
    if entry is None:
        raise NotFoundError(f"unknown experiment: {name}")
    experiment_path, experiment = entry
    _dir, rel = resolve_experiment_location(
        experiment_path,
        handle.project_root,
        experiments_base_dir(handle.project_root, handle.project),
    )
    try:
        with experiment_path.open("rb") as stream:
            # One byte past the cap distinguishes "exactly at the cap" from
            # "truncated" without a stat() race.
            raw = stream.read(max_bytes + 1)
    except FileNotFoundError:
        raise NotFoundError(f"{rel} is gone — {handle.wording.stale_selection}") from None
    truncated = len(raw) > max_bytes
    # errors="replace" also covers a cut mid-codepoint: the slice is by bytes,
    # and a mojibake tail beats a 500 on a legal file.
    text = raw[:max_bytes].decode("utf-8", errors="replace")
    return {
        "name": experiment.name,
        "path": rel,
        "yaml_text": text,
        "truncated": truncated,
        "digest": None if truncated else config_files.text_digest(text),
        "editable": not truncated,
    }


def report_payload(
    handle: ProjectHandle, name: str, *, error_detail: bool = True
) -> dict[str, Any]:
    """The §5.3 report payload for one experiment — ``abk run --report``'s own.

    Built under one pooled connection. The BAKE (HTML) is the door's, outside
    the checkout: the lock guards the connection, not the CPU.

    The degradations are honest rather than pretended. Without the metric
    configs the report carries no metric descriptions. Without a raw manager
    the no-copy default has no live cohort to count, which would otherwise read
    as a real "0 / 0" split beside a green SRM chip, so the payload's own
    warnings say so.

    **A cohort source that fails to validate costs the counts, not the page.**
    In the no-copy default the builder executes the assignment SQL for those
    counts, and a source that emptied or corrupted since the last run raises.
    The page is the whole point of the request, so the build falls back to the
    manager-less form and names the failure in the warnings. That is
    ``abk run``'s "never fail the run on a report" rule, applied to a read. A
    failure the retry reproduces is a genuinely broken read and propagates.

    ``error_detail=False`` names that failure by its TYPE only: the message is a
    driver's, and can quote the assignment SQL, a host or a user. The hosted
    report page passes ``handle.errors_exposed`` (m17 APP-9 review); the
    localhost dashboard keeps the operator's full text.
    """
    entry = handle.experiment_entry(name)
    if entry is None:
        raise NotFoundError(f"unknown experiment: {name}")
    _experiment_path, experiment = entry
    # Read before the checkout: `metrics` takes the selection lock, which a
    # reload holds for a whole re-resolve, and the one connection must not sit
    # idle behind it while the row fills queue.
    metrics = handle.metrics
    with handle.require_pool().checkout(wait=handle.pool_wait) as slot:
        return _report_payload(
            handle, experiment, metrics, slot.tables, slot.manager, error_detail=error_detail
        )


def _report_payload(
    handle: ProjectHandle,
    experiment: ExperimentConfig,
    metrics: Mapping[str, MetricConfig],
    tables: Any,
    manager: BaseDatabaseManager | None,
    *,
    error_detail: bool = True,
) -> dict[str, Any]:
    from abkit.reporting import build_report_payload
    from abkit.utils.datetime_utils import now_utc_naive

    def build(with_manager: BaseDatabaseManager | None) -> dict[str, Any]:
        return build_report_payload(
            experiment,
            tables,
            project=handle.project,
            metric_configs=metrics or None,
            # The builder never reads the clock (determinism) — the caller formats.
            generated_at=now_utc_naive().strftime("%Y-%m-%d %H:%M UTC"),
            manager=with_manager,
            project_root=handle.project_root,
        )

    note: str | None = None
    if manager is None and not experiment.assignment.cohort_copy.enabled:
        note = (
            f"{handle.wording.no_manager}, so this "
            "no-copy experiment's SRM chip shows ZERO observed units — the flag "
            "and p-value are still the persisted gate's own"
        )
        payload = build(None)
    else:
        try:
            payload = build(manager)
        except Exception as exc:  # noqa: BLE001 — the counts are not worth the page
            cause = f"{type(exc).__name__}: {exc}" if error_detail else type(exc).__name__
            note = (
                f"the cohort source could not be read ({cause}), so "
                "the SRM chip shows ZERO observed units — the flag and p-value are "
                "still the persisted gate's own"
            )
            payload = build(None)
    if note is not None:
        payload["warnings"] = [*payload["warnings"], note]
    return payload


__all__ = [
    "experiment_row",
    "experiment_source",
    "job_snapshot",
    "list_jobs",
    "report_payload",
    "selection",
    "selection_entries",
]

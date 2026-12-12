"""Exposure source: pushdown validation of the assignment cohort (m8 WP2).

Replaces the historical full-materialize-in-Python dedup loop — which pulled
EVERY raw assignment row into Python and ran a row-by-row ``seen``-dict pass —
with a single pushdown aggregation query that returns at most ONE row per
``(unit, variant)``::

    SELECT <unit_key>, variant, MIN(exposure_ts) AS exposure_ts
           [, MIN(stratum) AS stratum], COUNT(*) AS ab_row_count
    FROM (<rendered assignment sql>) _abk_raw
    GROUP BY <unit_key>, variant

The much smaller aggregated result then feeds the SAME cross-variant hard-error
and duplicate-row warning checks the Python loop used to run — byte-identical
messages (the m8 §0.5(d) compatibility gate). ``MIN()`` is portable across
ClickHouse / PostgreSQL / MySQL, sidestepping the dialect-specific
``argMin`` / ``DISTINCT ON`` problem; ``COUNT(*)`` recovers the collapsed
duplicate count so the "one-row-per-unit?" warning still fires even though the
``GROUP BY`` has already deduped the rows the old loop would have iterated.

**Stratum tie-break on MALFORMED input — a DISCLOSED, ACCEPTED divergence
(m8 §0.5(b)).** When duplicate rows for the same unit carry BOTH a different
``exposure_ts`` AND a different ``stratum``, ``MIN(exposure_ts)`` and
``MIN(stratum)`` resolve INDEPENDENTLY, so the snapshot keeps the earliest
``exposure_ts`` but the lexicographically-smallest ``stratum`` — which may be a
*different* row's stratum than the earliest-``exposure_ts`` row the historical
Python loop took both fields off. Such input already trips the loud
"one-row-per-unit?" duplicate warning, so an arbitrary stratum tie-break on
already-malformed data is acceptable and disclosed here rather than masked. On
a WELL-FORMED (one-row-per-unit) cohort there is exactly one row per group, so
no divergence is possible and the milestone's numeric-parity gate holds
exactly.

I/O posture: this module READS the assignment source through the manager and
never writes (mirrors ``abkit/validate/load.py``). Persistence stays in the
caller (``exposure_loader`` today; the WP5 incremental-copy engine when
``assignment.cohort_copy.enabled``).
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from abkit.config.experiment_config import ExperimentConfig
from abkit.core.period_planner import Grid
from abkit.database.manager import BaseDatabaseManager
from abkit.database.tables import TABLE_EXPOSURES
from abkit.loaders.query_template import (
    QueryTemplate,
    RenderWindow,
    as_derived_table,
    build_builtins,
)
from abkit.utils.datetime_utils import to_naive_utc

if TYPE_CHECKING:  # runtime import stays inside the factory (loaders → compute edge)
    from abkit.compute.recompute_backend import RecomputeBackend


class ExposureLoadError(Exception):
    """Raised when the assignment result violates the exposure contract."""


class EmptyCohortError(ExposureLoadError):
    """The assignment source returned no rows.

    A subclass so read-only surfaces (``abk plan``'s arrival rate, the report
    SRM chip) can politely SKIP a not-yet-launched experiment without string-
    matching the message, while genuine contract violations (missing columns,
    cross-variant conflicts) keep failing loudly. Existing handlers/tests that
    catch :class:`ExposureLoadError` see no behavior change.
    """


@dataclass
class ExposureSnapshot:
    """The validated, deduped cohort — the exact shape the old loop produced.

    ``counts`` is the SRM gate's observed per-variant unit count (the same
    contract as ``load_exposures``'s return value); ``by_unit`` maps each unit
    to its ``(variant, exposure_ts, stratum)`` (the shape of the historical
    ``seen`` dict); ``has_stratum`` records whether the source carried a
    ``stratum`` column.
    """

    counts: dict[str, int]
    by_unit: dict[Any, tuple[str, datetime | None, Any]]
    has_stratum: bool


def probe_has_stratum(manager: BaseDatabaseManager, rendered_sql: str) -> bool:
    """Fetch ONE row of the rendered source and report whether it has stratum.

    Mirrors the historical ``has_stratum = 'stratum' in rows[0]`` check
    (``exposure_loader`` pre-WP2) but reads a single row via ``LIMIT 1`` instead
    of the whole result set. Exposed for the WP4 ``build_cohort_backend``
    factory, which needs ``has_stratum`` for the ``ab_cohort_source`` builtin.
    """
    rows = manager.execute_query(
        f"SELECT * FROM {as_derived_table(rendered_sql, '_abk_probe')} LIMIT 1"
    )
    return bool(rows) and "stratum" in rows[0]


def _pushdown_sql(unit_key: str, rendered_sql: str, has_stratum: bool) -> str:
    """The one-row-per-(unit, variant) validation query (module docstring)."""
    stratum_sel = ", MIN(stratum) AS stratum" if has_stratum else ""
    return (
        f"SELECT {unit_key}, variant, MIN(exposure_ts) AS exposure_ts"
        f"{stratum_sel}, COUNT(*) AS ab_row_count "
        f"FROM {as_derived_table(rendered_sql, '_abk_raw')} "
        f"GROUP BY {unit_key}, variant"
    )


def validate_and_snapshot(
    manager: BaseDatabaseManager,
    experiment: ExperimentConfig,
    rendered_sql: str,
    has_stratum: bool | None = None,
) -> ExposureSnapshot:
    """Validate the rendered assignment source and return the deduped snapshot.

    Runs the pushdown aggregation query (module docstring) and applies the
    identical cross-variant / undeclared-variant / duplicate-row checks the
    historical Python loop applied — same error/warning wording (§0.5(d)).
    ``has_stratum`` may be supplied by a caller that already probed (WP4);
    otherwise it is derived from the source's own columns.
    """
    unit_key = experiment.unit_key

    # A raw LIMIT-1 probe carries the empty-cohort + missing-column checks:
    # they MUST run on the source's actual columns before the aggregation
    # references exposure_ts, or the DB raises an unknown-column error instead
    # of the friendly "must SELECT ..." message (the §0.5(d) text gate).
    probe = manager.execute_query(
        f"SELECT * FROM {as_derived_table(rendered_sql, '_abk_probe')} LIMIT 1"
    )
    if not probe:
        raise EmptyCohortError(
            f"assignment query for experiment '{experiment.name}' returned no rows "
            "— check the assignment SQL and its filters"
        )
    required = (unit_key, "variant", "exposure_ts")
    missing = [c for c in required if c not in probe[0]]
    if missing:
        raise ExposureLoadError(
            f"assignment query must SELECT {list(required)} (missing: {missing}). "
            "Columns present: " + ", ".join(sorted(probe[0]))
        )
    if has_stratum is None:
        has_stratum = "stratum" in probe[0]

    rows = manager.execute_query(_pushdown_sql(unit_key, rendered_sql, has_stratum))

    declared = set(experiment.assignment.variants)
    seen: dict[Any, tuple[str, Any, Any]] = {}  # unit -> (variant, exposure_ts, stratum)
    counts: dict[str, int] = {}
    duplicate_rows = 0
    for row in rows:
        unit = row[unit_key]
        variant = row["variant"]
        if variant not in declared:
            raise ExposureLoadError(
                f"assignment returned variant '{variant}' not declared in "
                f"assignment.variants {sorted(declared)}"
            )
        if unit in seen:
            # GROUP BY (unit, variant) makes each pair unique, so a repeated
            # unit here is ALWAYS a cross-variant conflict.
            prev_variant = seen[unit][0]
            raise ExposureLoadError(
                f"unit '{unit}' is assigned to BOTH '{prev_variant}' and "
                f"'{variant}' — the assignment source is corrupted; "
                "every downstream effect would be untrustworthy"
            )
        exposure_ts = to_naive_utc(row["exposure_ts"])
        stratum = row.get("stratum") if has_stratum else None
        seen[unit] = (variant, exposure_ts, stratum)
        counts[variant] = counts.get(variant, 0) + 1
        duplicate_rows += int(row["ab_row_count"]) - 1

    if duplicate_rows:
        warnings.warn(
            f"assignment for '{experiment.name}' returned {duplicate_rows} duplicate "
            f"unit rows — deduped to the earliest exposure_ts. Is the assignment "
            "query one-row-per-unit?",
            stacklevel=2,
        )

    return ExposureSnapshot(counts=counts, by_unit=seen, has_stratum=has_stratum)


def render_assignment_sql(
    manager: BaseDatabaseManager,
    experiment: ExperimentConfig,
    project_root: Path | None,
    grid: Grid,
    template: QueryTemplate | None = None,
    *,
    added_filters_override: str | None = None,
) -> str:
    """Render the experiment's assignment SQL over the grid's FULL window.

    The driver-identical render (m8 WP4 step 1): the window is
    ``[grid.start_ts, grid.horizon_ts)`` — the same tz-snapped edges the
    analysis windows use — so the direct-join source, the validation
    pushdown, and the persisted copy all see the one cohort definition.

    ``added_filters_override`` replaces the experiment's own
    ``assignment.added_filters`` for this render — the m8 WP5 incremental
    copy's ONE injection point: each batch appends its watermark bounds to
    the experiment's filters and re-renders (never a second jinja surface).
    """
    from abkit.compute.recompute_backend import dialect_of

    added_filters = (
        experiment.assignment.added_filters
        if added_filters_override is None
        else added_filters_override
    )
    builtins = build_builtins(
        experiment_id=experiment.name,
        unit_key=experiment.unit_key,
        variants=experiment.assignment.variants,
        added_filters=added_filters,
        window=RenderWindow(start_ts=grid.start_ts, end_ts=grid.horizon_ts),
        data_database=manager.data_location,
        internal_database=manager.internal_location,
        exposures_table=TABLE_EXPOSURES,
        dialect=dialect_of(manager),
    )
    template = template or QueryTemplate()
    return template.render(experiment.assignment.get_query_text(project_root), builtins)


def load_variant_map(
    manager: BaseDatabaseManager,
    experiment: ExperimentConfig,
    project_root: Path | None,
    grid: Grid,
) -> dict[str, str]:
    """One QUIET re-read of the live assignment source: ``{unit: variant}``.

    The m9 WP4 incremental reader's mid-run cohort-map refresh — paid ONLY
    when a state unit misses the LOAD snapshot (a unit enrolled between LOAD
    and the STATE render). Runs the same pushdown aggregation shape as
    :func:`validate_and_snapshot` and keeps BOTH of its hard errors — the
    cross-variant conflict and the undeclared variant (corruption fails
    loudly at every surface, the m8 doctrine), each naming the mid-run
    context so an operator can tell it from a LOAD-stage failure. What it
    skips is only the redundant half: the LIMIT-1 probe and the duplicate-row
    warning, since LOAD already validated and warned on this same source once
    this run (warning twice for one source was an R2 review finding).
    """
    rendered = render_assignment_sql(manager, experiment, project_root, grid)
    unit_key = experiment.unit_key
    declared = set(experiment.assignment.variants)
    rows = manager.execute_query(_pushdown_sql(unit_key, rendered, has_stratum=False))
    variant_map: dict[str, str] = {}
    for row in rows:
        unit = str(row[unit_key])
        variant = row["variant"]
        if variant not in declared:
            raise ExposureLoadError(
                f"assignment returned variant '{variant}' not declared in "
                f"assignment.variants {sorted(declared)} — detected while "
                "refreshing the incremental-read cohort map mid-run (the "
                "source changed since LOAD)"
            )
        previous = variant_map.get(unit)
        if previous is not None and previous != variant:
            raise ExposureLoadError(
                f"unit '{unit}' is assigned to BOTH '{previous}' and "
                f"'{variant}' — detected while refreshing the incremental-read "
                "cohort map mid-run (the source changed since LOAD); the "
                "assignment source is corrupted"
            )
        variant_map[unit] = variant
    return variant_map


def build_population_backend(
    manager: BaseDatabaseManager,
    experiment: ExperimentConfig,
) -> RecomputeBackend:
    """A backend for the COHORT-FREE population render (PLAN-2), built here on purpose.

    :func:`build_cohort_backend` is the ONE switch for every read that JOINS the
    cohort (the binding m8 §0.5(e) contract). This read does not: the population
    render swaps the cohort for a one-row synthetic relation, so there is no
    copy-vs-direct branch to take — and taking it anyway would be actively wrong,
    because direct mode renders and validates the assignment source, which for a
    not-yet-launched experiment returns no rows and raises ``EmptyCohortError``.
    That experiment is exactly the one ``abk plan --from-history`` exists for.

    Constructing it HERE rather than at the call site keeps the contract's real
    property — backend construction lives in this module, never scattered — and
    makes the one cohort-free exception visible beside the rule it excepts.
    """
    from abkit.compute.recompute_backend import RecomputeBackend

    return RecomputeBackend(manager, experiment, exposures_table=TABLE_EXPOSURES)


def build_audience_backend(
    manager: BaseDatabaseManager,
    experiment: ExperimentConfig,
    rendered_audience_sql: str,
) -> RecomputeBackend:
    """A backend whose cohort is an AUDIENCE (the audience plan), built here on purpose.

    The second cohort-free exception beside :func:`build_population_backend`,
    and the more faithful one: the audience is put where a running
    experiment's assignment goes — the direct-mode ``ab_cohort_source``
    subquery — shaped as an assignment (``<unit_key>``, ``variant``,
    ``exposure_ts``) with every unit under :data:`POPULATION_VARIANT` and its
    FIRST ``entry_ts`` as the exposure. The packaged macro then joins it like a
    cohort and keeps the ``event_time >= exposure_ts`` filter, so each metric is
    measured for exactly these people from the moment each of them entered —
    what the experiment itself will measure — with no edit to the metric.
    """
    from abkit.compute.recompute_backend import RecomputeBackend, dialect_of
    from abkit.loaders.query_template import POPULATION_VARIANT, as_derived_table

    # The macro compares the cohort's unit with the fact table's unit CAST TO A
    # STRING (the persisted cohort stores strings), so the audience's unit is
    # cast the same way — an integer id must not meet a string on ClickHouse.
    dialect = dialect_of(manager)
    unit = {
        "clickhouse": "toString(unit_id)",
        "postgres": "CAST(unit_id AS TEXT)",
    }.get(dialect, "CAST(unit_id AS CHAR)")
    source = (
        f"SELECT {unit} AS {experiment.unit_key}, '{POPULATION_VARIANT}' AS variant, "
        f"entry_ts AS exposure_ts FROM {as_derived_table(rendered_audience_sql, '_abk_aud')}"
    )
    return RecomputeBackend(
        manager,
        experiment,
        exposures_table=TABLE_EXPOSURES,
        direct_source_sql=source,
        has_stratum=False,
    )


def build_cohort_backend(
    manager: BaseDatabaseManager,
    experiment: ExperimentConfig,
    project_root: Path | None,
    grid: Grid,
    *,
    with_snapshot: bool = False,
    render_only: bool = False,
) -> tuple[RecomputeBackend, ExposureSnapshot | None]:
    """The ONE copy-vs-direct switch every cohort reader goes through.

    ``render_only=True`` (m17 APP-7b, review #11) is for a caller that wants
    the SQL, not the data — ``get_unit_query`` hands the rendered metric query
    to an agent who runs it elsewhere. Direct mode then skips
    ``validate_and_snapshot`` (which pulls the whole cohort into memory) and
    probes ``has_stratum`` with ONE ``LIMIT 1`` row; copy mode stays
    query-free. The cross-variant validation is not run, which is the point:
    whoever executes the SQL reads the live source, as ``abk run`` would.

    The binding inter-milestone contract (m8-implementation-plan.md §0.5(e)):
    no caller — present or future (M9's STATE writer/tail-scan included) —
    hand-rolls cohort SQL or re-implements this branch.

    - **copy mode** (``assignment.cohort_copy.enabled``): the backend joins
      the persisted ``_ab_exposures`` table — today's read path, unchanged
      and query-free here. The snapshot is rendered/validated only when
      ``with_snapshot=True`` (the driver, which persists it and feeds the
      SRM gate); read-only callers get ``None`` and stay cheap.
    - **direct mode** (the default): renders the assignment SQL once,
      validates it (``validate_and_snapshot`` — the cross-variant hard error
      fires HERE, before any metric joins a corrupted live source), and
      threads the rendered SQL + the probed ``has_stratum`` into the
      backend's ``ab_cohort_source`` builtin. The render + one aggregation
      query per invocation is the documented no-copy cost/freshness
      tradeoff (WP4 risk note): read-only commands see the LIVE source, not
      the last run's frozen copy.

    Read-only by design: persistence stays with the caller that owns writes
    (the driver's copy-mode ``persist_snapshot``) — ``abk validate``/explore
    must never write ``_ab_exposures``.
    """
    from abkit.compute.recompute_backend import RecomputeBackend

    copy_enabled = experiment.assignment.cohort_copy.enabled
    if render_only:
        if with_snapshot:
            raise ValueError("render_only and with_snapshot are mutually exclusive")
        if copy_enabled:
            return RecomputeBackend(manager, experiment, exposures_table=TABLE_EXPOSURES), None
        rendered = render_assignment_sql(manager, experiment, project_root, grid)
        probe = manager.execute_query(
            f"SELECT * FROM {as_derived_table(rendered, '_abk_probe')} LIMIT 1"
        )
        if not probe:
            # `abk run` refuses here too (EmptyCohortError). Rendering anyway
            # would bake `NULL AS stratum` into SQL that, run once units arrive,
            # differs from what the pipeline renders then.
            raise EmptyCohortError(
                f"experiment '{experiment.name}' has no enrolled units yet — there is "
                "nothing to render a per-unit query for"
            )
        backend = RecomputeBackend(
            manager,
            experiment,
            direct_source_sql=rendered,
            has_stratum="stratum" in probe[0],
        )
        return backend, None
    if copy_enabled and not with_snapshot:
        return RecomputeBackend(manager, experiment, exposures_table=TABLE_EXPOSURES), None

    rendered = render_assignment_sql(manager, experiment, project_root, grid)
    snapshot = validate_and_snapshot(manager, experiment, rendered)
    if copy_enabled:
        backend = RecomputeBackend(manager, experiment, exposures_table=TABLE_EXPOSURES)
    else:
        backend = RecomputeBackend(
            manager,
            experiment,
            direct_source_sql=rendered,
            has_stratum=snapshot.has_stratum,
        )
    return backend, snapshot

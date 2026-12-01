"""``abk export`` — one cutoff's per-unit data, as a file (m17 APP-7a).

Read-only and lock-free, like ``abk verify-incremental``: the load goes
through ``build_cohort_backend`` and the SAME ``load_cutoff`` the pipeline's
recompute path uses, so the file holds exactly the units, arms, covariate and
strata a confirmatory row at that cutoff was computed from.

**Certification.** After writing, the export runs the pipeline's own analyze
over the data it wrote and compares the result with the persisted
``_ab_results`` row. Only when every declared pair matches (discrete fields
exactly, continuous ones at rel 1e-9) does the sidecar record the row's
numbers — and only then can a later ``compare_file`` report
``reproduces_row`` as True or False. On live data the warehouse may have moved
since the row was computed (late events, a growing cohort); the sidecar then
says so and ``reproduces_row`` stays ``None``: parity is not claimed there.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from abkit import __version__
from abkit.config import ExperimentConfig, MetricConfig, ProjectConfig
from abkit.config.experiment_config import ComparisonConfig
from abkit.core.period_planner import Cutoff
from abkit.database.internal_tables import InternalTablesManager
from abkit.database.manager import BaseDatabaseManager
from abkit.loaders.exposure_source import build_cohort_backend
from abkit.local.compare import PairResult, numbers_match, pair_key, persisted_numbers
from abkit.local.errors import LocalError
from abkit.local.files import write_unit_file
from abkit.local.settings import method_settings
from abkit.local.sidecar import Sidecar, sidecar_path


@dataclass(frozen=True)
class ExportOutcome:
    path: Path
    sidecar: Path
    rows: int
    end_ts: datetime
    certified: bool
    note: str | None


def resolve_cutoff(
    experiment: ExperimentConfig,
    project: ProjectConfig,
    tables: InternalTablesManager,
    comparison: ComparisonConfig,
    at: datetime | None,
) -> Cutoff:
    """The grid cutoff at *at* (naive UTC), or the latest computed one."""
    grid = experiment.grid(limit=project.limits.max_looks)
    if at is None:
        computed: set[datetime] = set()
        if tables.results_table_exists():
            computed = tables.list_computed_cutoffs(
                experiment.name, comparison.metric, comparison.method.method_config_id
            )
        on_grid = [c for c in grid.cutoffs if c.end_ts in computed]
        if not on_grid:
            raise LocalError(
                f"{experiment.name}/{comparison.metric} has no computed cutoff on the "
                "current grid — pass --at with one of the grid's cutoffs"
            )
        return on_grid[-1]
    for cutoff in grid.cutoffs:
        if cutoff.end_ts == at:
            return cutoff
    nearest = sorted(grid.cutoffs, key=lambda c: abs((c.end_ts - at).total_seconds()))[:3]
    raise LocalError(
        f"{at:%Y-%m-%d %H:%M:%S} UTC is not a cutoff of {experiment.name}'s grid; the "
        "nearest are "
        + ", ".join(f"{c.end_ts:%Y-%m-%d %H:%M:%S}" for c in sorted(nearest))
        + " (UTC)"
    )


def _certify(
    settings: dict[str, Any],
    pairs: list[PairResult],
    persisted: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]] | None, str | None]:
    if not persisted:
        return None, "no confirmatory row at this cutoff — nothing to reproduce"
    by_pair = {(row["name_1"], row["name_2"]): row for row in persisted}
    certified: dict[str, dict[str, Any]] = {}
    for pair in pairs:
        row = by_pair.get((pair.name_1, pair.name_2))
        if row is None:
            return None, f"no confirmatory row for {pair.name_1} vs {pair.name_2} at this cutoff"
        if str(row.get("ci_kind") or "fixed") != "fixed":
            return None, "the confirmatory row is always-valid; a single cutoff cannot reproduce it"
        if float(row["alpha"]) != float(settings["effective_alpha"]):
            return None, (
                "the confirmatory row was computed at a different alpha than the "
                "config resolves now — re-run `abk run` before claiming parity"
            )
        expected = persisted_numbers(row)
        if not numbers_match(pair.numbers(), expected):
            return None, (
                "the warehouse no longer reproduces the confirmatory row (late data or a "
                "live cohort moved it since `abk run`) — parity is not claimed"
            )
        certified[pair_key(pair.name_1, pair.name_2)] = expected
    return certified, None


def export_cutoff(
    manager: BaseDatabaseManager,
    tables: InternalTablesManager,
    experiment: ExperimentConfig,
    comparison: ComparisonConfig,
    metric: MetricConfig,
    project: ProjectConfig,
    out: Path,
    *,
    project_root: Path | None,
    at: datetime | None = None,
) -> ExportOutcome:
    """Write *out* and its sidecar for one (comparison, cutoff)."""
    from abkit.pipeline.analyze import analyze_cutoff, effective_alphas  # noqa: PLC0415

    settings = method_settings(experiment, comparison, metric, project)
    if settings["ci_kind"] == "always_valid":
        raise LocalError(
            f"{experiment.name}/{metric.name} runs under the sequential (always-valid) "
            "mode, whose width is anchored at the series' first usable look — an export "
            "of one cutoff cannot be compared against it"
        )
    cutoff = resolve_cutoff(experiment, project, tables, comparison, at)
    grid = experiment.grid(limit=project.limits.max_looks)
    backend, _ = build_cohort_backend(manager, experiment, project_root, grid)
    metric_sql = metric.get_query_text(project_root)
    loaded = backend.load_cutoff(comparison, metric, metric_sql, grid, cutoff)

    written = write_unit_file(
        out, loaded, metric_type=metric.type, variants=experiment.assignment.variants
    )
    outcomes = analyze_cutoff(
        experiment,
        comparison,
        metric,
        loaded,
        cutoff.end_ts,
        effective_alphas(experiment, project),
        project,
    )
    pairs = [PairResult.from_outcome(o) for o in outcomes]
    persisted: list[dict[str, Any]] = []
    if tables.results_table_exists():
        persisted = [
            row
            for row in tables.load_results(
                experiment.name, metric=metric.name, method_config_id=settings["method_config_id"]
            )
            if row["end_ts"] == cutoff.end_ts
        ]
    rows, note = _certify(settings, pairs, persisted)

    names = {c: c for c in written["columns"]}
    sidecar = Sidecar(
        experiment=experiment.name,
        metric=metric.name,
        end_ts=cutoff.end_ts,
        pairs=settings["pairs"],
        n_samples=comparison.method.params.get("n_samples"),
        min_units_per_arm=settings["min_units_per_arm"],
        covariate_joined=written["covariate_joined"],
        stratum_column=written["stratum_column"],
        stratum_type=written["stratum_type"],
        settings=settings,
        columns=names,
        rows=rows,
        rows_note=note,
        abkit_version=__version__,
    )
    sidecar.write(out)
    return ExportOutcome(
        path=out,
        sidecar=sidecar_path(out),
        rows=written["rows"],
        end_ts=cutoff.end_ts,
        certified=rows is not None,
        note=note,
    )


__all__ = ["ExportOutcome", "export_cutoff", "resolve_cutoff"]

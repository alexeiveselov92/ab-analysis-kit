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

import dataclasses
import json
import os
import secrets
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
from abkit.local.compare import (
    PairResult,
    numbers_match,
    pair_key,
    pairs_from_file,
    persisted_numbers,
)
from abkit.local.errors import LocalError
from abkit.local.files import read_unit_file, write_unit_file
from abkit.local.settings import check_settings, method_settings
from abkit.local.sidecar import Sidecar, file_digest, sidecar_path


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
                "current grid — name one of the grid's cutoffs (`--at` / `at`)"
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
    """Write *out* and its sidecar for one (comparison, cutoff).

    Both files land ATOMICALLY and as a pair: each is written under a temporary
    name and renamed into place only once both are complete, and a sidecar left
    by an earlier export is removed before the new data file appears. A failed
    re-export therefore never leaves new data beside an old sidecar (an old
    cutoff, old certified rows, an old seed). The sidecar also records the data
    file's sha256, so a file edited afterwards stops claiming a reproduction.
    """
    out = Path(out)
    if not out.parent.is_dir():
        raise LocalError(f"{out.parent}: no such directory")
    settings = method_settings(experiment, comparison, metric, project)
    check_settings(settings)  # the sequential (always-valid) refusal lives there
    cutoff = resolve_cutoff(experiment, project, tables, comparison, at)
    grid = experiment.grid(limit=project.limits.max_looks)
    backend, _ = build_cohort_backend(manager, experiment, project_root, grid)
    metric_sql = metric.get_query_text(project_root)
    loaded = backend.load_cutoff(comparison, metric, metric_sql, grid, cutoff)

    persisted: list[dict[str, Any]] = []
    if tables.results_table_exists():
        persisted = [
            row
            for row in tables.load_results(
                experiment.name, metric=metric.name, method_config_id=settings["method_config_id"]
            )
            if row["end_ts"] == cutoff.end_ts
        ]

    token = secrets.token_hex(6)
    tmp_data = out.with_name(f".{out.stem}.{token}.partial{out.suffix}")
    tmp_sidecar = out.with_name(f".{out.name}.{token}.partial.json")
    final_sidecar = sidecar_path(out)
    try:
        written = write_unit_file(
            tmp_data,
            loaded,
            metric_type=metric.type,
            variants=experiment.assignment.variants,
            with_covariate=bool(settings["uses_covariate"]),
            with_stratum=bool(settings["has_stratum"]),
        )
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
            columns={c: c for c in written["columns"]},
            file_sha256=file_digest(tmp_data),
            file_rows=written["rows"],
            abkit_version=__version__,
        )
        # Certify the FILE, through the path compare_file runs — not the
        # in-memory load: only a read-back can see a round-trip defect (a
        # column the header lacks, a stratum that came back another type).
        pairs = pairs_from_file(read_unit_file(tmp_data), settings, sidecar)
        rows, note = _certify(settings, list(pairs), persisted)
        sidecar = dataclasses.replace(sidecar, rows=rows, rows_note=note)
        tmp_sidecar.write_text(
            json.dumps(sidecar.to_dict(), indent=2, sort_keys=True) + "\n", "utf-8"
        )
        # the old sidecar goes FIRST: a crash between the two renames then
        # leaves new data with no sidecar (nothing claimed), never with the
        # previous export's (a wrong cutoff, wrong rows, a wrong seed)
        final_sidecar.unlink(missing_ok=True)
        os.replace(tmp_data, out)
        os.replace(tmp_sidecar, final_sidecar)
    finally:
        tmp_data.unlink(missing_ok=True)
        tmp_sidecar.unlink(missing_ok=True)
    return ExportOutcome(
        path=out,
        sidecar=final_sidecar,
        rows=written["rows"],
        end_ts=cutoff.end_ts,
        certified=rows is not None,
        note=note,
    )


__all__ = ["ExportOutcome", "export_cutoff", "resolve_cutoff"]

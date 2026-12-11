"""The per-look cohort snapshot: ``_ab_cohort_looks`` (m18 RO-2).

``abk run`` writes, for every complete look, each declared arm's exposed units
as of that look and the look's SRM — the launch-validation view ("was the
split healthy on day 3?") that the rows' own ``srm_flag`` cannot answer,
because at daily cadence that stamp tests the cohort through RUN time.

**Descriptive only (m18 D4).** Nothing here feeds a verdict: the readout's SRM
gate keeps reading ``_ab_results.srm_flag``. In particular the sub-day gate in
COPY mode reads the persisted ``_ab_exposures`` stream, while this table counts
the LIVE validated snapshot in both modes — a pre-existing departure from the
m8 rule that feeds a verdict gate, so fixing it would move SRM verdicts and is
a named follow-up, not part of M18.

The counting is the shared ``core.exposure_counting`` math — the SAME
``bucket_timestamps``/``count_stream`` the direct-mode sub-day gate uses — and
the SRM is the existing ``srm_check`` (daily-or-coarser) or
``sequential_multinomial_srm`` (sub-day): per-look counts at any cadence are
that machinery generalised, not new math.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from abkit import __version__
from abkit.core.exposure_counting import bucket_timestamps, count_stream
from abkit.stats.srm import SrmResult, sequential_multinomial_srm, srm_check

if TYPE_CHECKING:
    from abkit.config.experiment_config import ExperimentConfig
    from abkit.database.internal_tables import InternalTablesManager
    from abkit.loaders.exposure_source import ExposureSnapshot

__all__ = [
    "CohortLooksRefresh",
    "cohort_look_records",
    "live_count_stream",
    "per_look_srm",
    "refresh_cohort_looks",
]


def live_count_stream(
    snapshot: ExposureSnapshot, looks: Sequence[datetime], variants: Sequence[str]
) -> list[dict[str, int]]:
    """Per-arm units first exposed before each look, off the LIVE snapshot."""
    per_variant = bucket_timestamps(
        ((variant, ts) for variant, ts, _ in snapshot.by_unit.values()), list(variants)
    )
    return count_stream(per_variant, list(looks), list(variants))


def per_look_srm(
    experiment: ExperimentConfig, stream: Sequence[Mapping[str, int]]
) -> list[SrmResult | None]:
    """The SRM of each look's counts, by the test the cadence's gate uses.

    Sub-day: the anytime-valid e-process, which is a RUNNING statistic — one
    result per look, each valid at that look whatever came before. Daily or
    coarser: the chi-square on that look's own counts; a look with no exposed
    unit yet has nothing to test and answers ``None`` (``srm_check`` refuses an
    all-zero vector, and a chi-square "pass" there would be a fabrication).
    """
    split = experiment.assignment.expected_split
    if experiment.is_sub_day():
        return list(sequential_multinomial_srm([dict(c) for c in stream], split))
    return [
        srm_check(dict(counts), split) if sum(counts.values()) > 0 else None for counts in stream
    ]


def cohort_look_records(
    experiment: ExperimentConfig,
    looks: Sequence[datetime],
    stream: Sequence[Mapping[str, int]],
) -> list[dict[str, Any]]:
    """One record per look × declared arm (no ``computed_at`` — the write stamps it)."""
    kind = "sequential_multinomial" if experiment.is_sub_day() else "chi2"
    split = experiment.assignment.expected_split
    records: list[dict[str, Any]] = []
    for look, counts, srm in zip(looks, stream, per_look_srm(experiment, stream), strict=True):
        for variant in experiment.assignment.variants:
            records.append(
                {
                    "experiment": experiment.name,
                    "end_ts": look,
                    "variant": variant,
                    "units": int(counts.get(variant, 0)),
                    "expected_share": float(split[variant]),
                    "srm_kind": srm.kind if srm is not None else kind,
                    "srm_pvalue": float(srm.pvalue) if srm is not None else None,
                    "srm_flag": bool(srm.srm_flag) if srm is not None else False,
                    "e_value": (
                        float(srm.e_value) if srm is not None and srm.e_value is not None else None
                    ),
                    "abkit_version": __version__,
                }
            )
    return records


@dataclass(frozen=True)
class CohortLooksRefresh:
    looks: int
    rows: int
    removed_looks: int
    removed_variants: int


def refresh_cohort_looks(
    tables: InternalTablesManager,
    experiment: ExperimentConfig,
    looks: Sequence[datetime],
    stream: Sequence[Mapping[str, int]],
) -> CohortLooksRefresh:
    """Rewrite every complete look; then delete looks and arms that left the grid.

    INSERT first, DELETE second, and the delete set is derived from the TABLE,
    not from what this run wrote: a run that died in between leaves a stale key
    the next run's read still finds.
    """
    records = cohort_look_records(experiment, looks, stream)
    stored_looks, stored_variants = tables.cohort_look_keys(experiment.name)
    rows = tables.save_cohort_looks(records, tables.next_version_ts()) if records else 0
    gone_looks = stored_looks - set(looks)
    gone_variants = stored_variants - set(experiment.assignment.variants)
    if gone_looks or gone_variants:
        tables.delete_cohort_looks(experiment.name, gone_looks, gone_variants)
    return CohortLooksRefresh(
        looks=len(looks),
        rows=rows,
        removed_looks=len(gone_looks),
        removed_variants=len(gone_variants),
    )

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

import math
from collections.abc import Collection, Mapping, Sequence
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
                    "srm_pvalue": _finite(srm.pvalue) if srm is not None else None,
                    "srm_flag": bool(srm.srm_flag) if srm is not None else False,
                    "e_value": _finite(srm.e_value) if srm is not None else None,
                    "abkit_version": __version__,
                }
            )
    return records


def _finite(value: float | None) -> float | None:
    """NaN/inf → NULL, the ``enrich._clean`` contract.

    Not cosmetic: the e-process saturates to ``inf`` once its log Bayes factor
    passes ~709 — an ordinary state for a grossly broken split, and a running
    max, so every later look stays there — and MySQL refuses ``inf`` outright.
    Unmapped, the experiment with the worst SRM is the one whose every run
    fails. ``srm_pvalue = 0`` and ``srm_flag`` still say what happened.
    """
    if value is None or not math.isfinite(value):
        return None
    return float(value)


@dataclass(frozen=True)
class CohortLooksRefresh:
    looks: int
    rows: int
    #: stored looks / arms that left the grid — removed by ONE delete
    removed_looks: int
    removed_variants: int


def refresh_cohort_looks(
    tables: InternalTablesManager,
    experiment: ExperimentConfig,
    looks: Sequence[datetime],
    stream: Sequence[Mapping[str, int]],
    grid_looks: Collection[datetime],
) -> CohortLooksRefresh:
    """Rewrite every complete look; drop what left the grid in ONE statement.

    *looks* are the complete looks (what is written); *grid_looks* every
    cutoff of the current grid (what may stay). A stored look still in the grid
    but no longer complete — a raised ``data_lag`` — is left alone (the RO-2
    contract deletes only what LEFT the grid).

    When something did leave, the delete is ``computed_at <`` this write's
    stamp: every key the run keeps was just rewritten with a newer one, so one
    statement removes every stale look and arm together. A per-look delete was
    one synchronous ClickHouse mutation per look — 722 of them for an hourly
    two-month experiment moved to a 2h cadence (review, reproduced). The
    trigger is read from the TABLE, so a run that died between the insert and
    the delete leaves a stale key the next run still finds.
    """
    records = cohort_look_records(experiment, looks, stream)
    stored_looks, stored_variants = tables.cohort_look_keys(experiment.name)
    computed_at = tables.next_version_ts()
    rows = tables.save_cohort_looks(records, computed_at) if records else 0
    gone_looks = stored_looks - set(grid_looks)
    gone_variants = stored_variants - set(experiment.assignment.variants)
    if gone_looks or gone_variants:
        tables.delete_cohort_looks_before(experiment.name, computed_at)
    return CohortLooksRefresh(
        looks=len(looks),
        rows=rows,
        removed_looks=len(gone_looks),
        removed_variants=len(gone_variants),
    )

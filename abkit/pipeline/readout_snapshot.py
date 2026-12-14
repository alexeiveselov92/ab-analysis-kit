"""The readout snapshot: ``readout.evaluate()`` persisted per look (m18 RO-1).

The pipeline's ``readout`` step. A consumer that reads abkit only through the
warehouse cannot call ``evaluate()``, and a p-value is not a verdict — so the
decision every abkit surface shows is written down, per look, by abkit itself
(docs/specs/m18-implementation-plan.md §0.1). Nothing here decides anything:
the readout at look *t* is ``evaluate(rows with end_ts ≤ t)``, the per-row
composed significance is ``readout.composed_significance_by_row``, and this
module only arranges their answers into rows and decides which looks need
writing again.

**Which looks a run re-evaluates is derived from PERSISTED state** — never
from what the run remembers writing (m18 RO-1(c), review finding 1). A look's
readout is a function of the rows up to it and of the configuration, so each
look stores a digest of the first and the snapshot stores a hash of the second
(``readout_config_id``). A run that finds the hash moved rewrites everything;
otherwise it re-evaluates from the earliest look whose digest moved, appeared
or vanished. That sees what a run did not do itself: rows from an earlier run
that stopped before this step, rows ``abk clean`` deleted, a concurrent writer
on ClickHouse (whose lock is advisory).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from abkit import __version__
from abkit.config.experiment_config import ExperimentConfig
from abkit.config.project_config import ProjectConfig
from abkit.database.internal_tables import InternalTablesManager
from abkit.pipeline.readout import (
    READOUT_VERSION,
    ExperimentReadout,
    composed_significance_by_row,
    declared_look_set,
    evaluate,
)
from abkit.utils.json_utils import json_dumps_sorted


def readout_input_rows(experiment: ExperimentConfig, tables: InternalTablesManager) -> list[dict]:
    """The rows every live readout door evaluates — and so the snapshot too.

    All of the experiment's ``_ab_results`` rows (every ``method_config_id``,
    so ``evaluate()``'s orphaned-series warning can fire) minus the arm pairs
    the config no longer declares. ONE definition: ``notify.dispatch``'s
    ``load_experiment_readout`` — which MCP ``get_readout`` also calls — is a
    caller of this, so the persisted ``warnings`` cannot drift from what those
    doors print (m18 RO-1(e)). Empty when there is no table or no row.
    """
    if not tables.results_table_exists():
        return []
    loaded = tables.load_results(experiment.name)
    if not loaded:
        return []
    kept, _dropped = experiment.split_declared_rows(loaded)
    return kept


def readout_config_id(experiment: ExperimentConfig, project: ProjectConfig | None) -> str:
    """The hash of every CONFIG input ``evaluate()`` reads, resolved and in order.

    Composed ONLY here (the m9 ``state_series_key`` lesson: a hand-composed
    identity drops a field). ``tests/pipeline/test_readout_snapshot.py``
    enumerates the config attributes ``readout.py`` reaches and fails on one
    this payload does not cover. ORDER matters wherever ``evaluate()`` iterates:
    under ``vs_control`` a treatment reorder keeps the pair set but moves the
    rollup's tie-break and the verdict order. ``READOUT_VERSION`` covers a
    change to the decision code itself, which moves readouts with no config
    edit at all.
    """
    statistics = project.statistics if project is not None else None
    correction = experiment.correction or (statistics.correction if statistics else "none")
    guardrail_correction = experiment.guardrail_correction or (
        statistics.guardrail_correction if statistics else "inherit"
    )
    secondary_correction = experiment.secondary_correction or (
        statistics.secondary_correction if statistics else "inherit"
    )
    payload = {
        "readout_version": READOUT_VERSION,
        "comparisons": [
            {
                "metric": c.metric,
                "is_main_metric": c.is_main_metric,
                "is_guardrail": c.is_guardrail,
                "method_config_id": c.method.method_config_id,
                "desired_direction": c.desired_direction,
                "min_effect": c.min_effect,
            }
            for c in experiment.comparisons
        ],
        "variants": list(experiment.assignment.variants),
        "control": experiment.control,
        "contrast_pairs": [list(pair) for pair in experiment.contrast_pairs()],
        "stabilization_days": experiment.readout.stabilization_days,
        "guardrail_policy": experiment.readout.guardrail_policy,
        "correction": correction,
        "guardrail_correction": guardrail_correction,
        "secondary_correction": secondary_correction,
        # horizon_seconds() and is_sub_day() read these; the rows carry the rest
        "start_ts": experiment.start_instant().isoformat(),
        "horizon_ts": experiment.horizon_instant().isoformat(),
        "cadence": experiment.cadence_canonical_json(),
        "timezone": experiment.timezone,
        "sequential_enabled": experiment.sequential.enabled,
    }
    return hashlib.sha256(json_dumps_sorted(payload).encode("utf-8")).hexdigest()


def cumulative_digests(
    inputs: Sequence[dict[str, Any]], looks: Sequence[datetime]
) -> dict[datetime, str]:
    """``count|max(created_at)`` over every input row with ``end_ts ≤`` each look.

    CUMULATIVE, not per look (an as-built strengthening of RO-1(c)): the
    readout at a look reads every earlier row, including rows at an ``end_ts``
    that is not itself a snapshot look — an orphaned series' cutoff, say. A
    per-look digest would not notice ``abk clean`` deleting those, and the
    orphaned-series warning persisted at every later look would survive it.

    Rows are only ever rewritten with a NEWER ``created_at`` (the strictly
    monotonic LWW version), so a change moves the max, and a pure deletion
    moves the count.
    """
    ordered = sorted(inputs, key=lambda row: row["end_ts"])
    digests: dict[datetime, str] = {}
    count = 0
    latest: datetime | None = None
    index = 0
    for look in sorted(looks):
        while index < len(ordered) and ordered[index]["end_ts"] <= look:
            created = ordered[index].get("created_at")
            if created is not None and (latest is None or created > latest):
                latest = created
            count += 1
            index += 1
        stamp = latest.isoformat(timespec="milliseconds") if latest is not None else "-"
        digests[look] = f"{count}|{stamp}"
    return digests


def _comparison_role(comparison: Any) -> str:
    if comparison.is_main_metric:
        return "main"
    if comparison.is_guardrail:
        return "guardrail"
    return "secondary"


def _json_list(values: Sequence[Any]) -> str:
    return json_dumps_sorted(list(values))


def look_records(
    experiment: ExperimentConfig,
    readout: ExperimentReadout,
    look: datetime,
    significance: dict[tuple[str, str, str, Any], bool],
    *,
    config_id: str,
    digest: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """One look's ``_ab_readouts`` and ``_ab_rollups`` records (no ``computed_at``).

    Every declared ``comparison × pair`` gets a row, whether or not it has a
    result row at this look: a main pair's verdict can rest on an earlier row
    (``verdict_end_ts``), and a missing row is itself what a consumer must be
    able to see. ``significant`` is NULL where the family rule was not asked.
    """
    control = experiment.control
    pairs = experiment.contrast_pairs()
    verdicts = {(v.metric, v.name_1, v.name_2): v for v in readout.verdicts}
    stamps = {"readout_config_id": config_id, "abkit_version": __version__}

    readout_rows: list[dict[str, Any]] = []
    for comparison in experiment.comparisons:
        role = _comparison_role(comparison)
        for name_1, name_2 in pairs:
            record: dict[str, Any] = {
                "experiment": experiment.name,
                "metric": comparison.metric,
                "name_1": name_1,
                "name_2": name_2,
                "end_ts": look,
                "method_config_id": comparison.method.method_config_id,
                "comparison_role": role,
                "pair_role": "vs_control" if control in (name_1, name_2) else "treatment_pair",
                "significant": significance.get((comparison.metric, name_1, name_2, look)),
                "verdict": None,
                "verdict_end_ts": None,
                "judged": None,
                "family_divergence": None,
                "rationale": None,
                "caveats": None,
                "pair_mde": None,
                "min_effect": None,
                "guardrail_regressed": None,
                **stamps,
            }
            if role == "main":
                verdict = verdicts[(comparison.metric, name_1, name_2)]
                record.update(
                    verdict=verdict.verdict,
                    verdict_end_ts=verdict.end_ts,
                    judged=verdict.judged,
                    family_divergence=verdict.family_divergence,
                    rationale=_json_list(verdict.rationale),
                    caveats=_json_list(verdict.caveats),
                    pair_mde=verdict.mde,
                    min_effect=verdict.min_effect,
                )
            elif role == "guardrail":
                # The check every main verdict for this pair consulted — one
                # function of the pair's own guardrail series, so any main
                # metric's copy is THE answer.
                record["guardrail_regressed"] = next(
                    (
                        status.regressed
                        for verdict in readout.verdicts
                        if (verdict.name_1, verdict.name_2) == (name_1, name_2)
                        for status in verdict.guardrails
                        if status.metric == comparison.metric
                    ),
                    None,
                )
            readout_rows.append(record)

    rollup_rows = [
        {
            "experiment": experiment.name,
            "metric": rollup.metric,
            "end_ts": look,
            "leader": rollup.leader,
            "separation": rollup.separation,
            "indistinguishable": _json_list(rollup.indistinguishable),
            "losers": _json_list(rollup.losers),
            "guardrail_regressed": _json_list(rollup.guardrail_regressed),
            "rationale": _json_list(rollup.rationale),
            "caveats": _json_list(rollup.caveats),
            "srm_flag": readout.srm_flag,
            "srm_pvalue": readout.srm_pvalue,
            "leaders_agree": readout.leaders_agree,
            "warnings": _json_list(readout.warnings),
            "input_digest": digest,
            **stamps,
        }
        for rollup in readout.rollups
    ]
    return readout_rows, rollup_rows


@dataclass
class ReadoutRefresh:
    """What one ``readout`` step did to the snapshot."""

    #: ``rewrite`` (identity moved, or no snapshot yet), ``incremental`` (from
    #: the earliest moved look), ``current`` (nothing moved — nothing written)
    mode: Literal["rewrite", "incremental", "current"]
    looks_evaluated: int = 0
    looks_deleted: int = 0
    rows_written: int = 0
    #: the earliest re-evaluated look (``None`` for a rewrite or ``current``)
    from_look: datetime | None = None

    def describe(self) -> str:
        if self.mode == "current":
            return "snapshot current — no look moved"
        verb = (
            "rewrote the snapshot"
            if self.mode == "rewrite"
            else f"re-evaluated from {self.from_look:%Y-%m-%d %H:%M}"
        )
        deleted = f", {self.looks_deleted} vanished look(s) removed" if self.looks_deleted else ""
        return f"{verb}: {self.looks_evaluated} look(s){deleted}"


def refresh_readout_snapshot(
    experiment: ExperimentConfig,
    project: ProjectConfig | None,
    tables: InternalTablesManager,
    *,
    log: Callable[[str], None] = lambda _line: None,
) -> ReadoutRefresh:
    """Bring ``_ab_readouts``/``_ab_rollups`` up to date for one experiment.

    Runs under the pipeline lock, after COMPUTE (or alone, ``--steps
    readout``). Reads ``_ab_results`` only — no warehouse fact query, no cohort
    render — so it backfills a concluded experiment and refreshes the snapshot
    after a readout-knob edit that changes no row.
    """
    config_id = readout_config_id(experiment, project)
    inputs = tables.results_look_inputs(experiment.name)
    looks = sorted(declared_look_set(experiment, inputs))
    digests = cumulative_digests(inputs, looks)
    stored = tables.readout_snapshot_state(experiment.name)

    rewrite = not stored or any(stored_id != config_id for _, stored_id in stored.values())
    vanished: set[datetime] = set()
    from_look: datetime | None = None
    if rewrite:
        if not looks and not stored:
            return ReadoutRefresh(mode="current")
        to_evaluate = looks
    else:
        vanished = set(stored) - set(looks)
        moved = [look for look in looks if stored.get(look, ("", ""))[0] != digests[look]]
        candidates = moved + sorted(vanished)
        if not candidates:
            return ReadoutRefresh(mode="current")
        from_look = min(candidates)
        to_evaluate = [look for look in looks if look >= from_look]

    readout_rows: list[dict[str, Any]] = []
    rollup_rows: list[dict[str, Any]] = []
    if to_evaluate:
        rows = readout_input_rows(experiment, tables)
        significance = composed_significance_by_row(experiment, rows, project=project)
        for look in to_evaluate:
            # Exactly what a live door would hand `evaluate()` at this look:
            # the same rows, in the same order, cut at the look.
            upto = [row for row in rows if row["end_ts"] <= look]
            readout = evaluate(experiment, upto, project=project)
            look_readouts, look_rollups = look_records(
                experiment,
                readout,
                look,
                significance,
                config_id=config_id,
                digest=digests[look],
            )
            readout_rows.extend(look_readouts)
            rollup_rows.extend(look_rollups)

    computed_at = tables.next_version_ts()
    written = tables.save_readout_snapshot(readout_rows, rollup_rows, computed_at)
    if rewrite:
        tables.delete_readouts_before(experiment.name, computed_at)
    elif vanished:
        tables.delete_readout_looks(experiment.name, vanished)

    refresh = ReadoutRefresh(
        mode="rewrite" if rewrite else "incremental",
        looks_evaluated=len(to_evaluate),
        looks_deleted=len(vanished),
        rows_written=written,
        from_look=from_look,
    )
    log(f"READOUT {experiment.name}: {refresh.describe()}")
    return refresh


__all__ = [
    "ReadoutRefresh",
    "cumulative_digests",
    "look_records",
    "readout_config_id",
    "readout_input_rows",
    "refresh_readout_snapshot",
]

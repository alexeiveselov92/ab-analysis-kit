"""m18 RO-3 — the readout's inputs in ``_ab_experiments``, through a real run.

``catalog_record`` is unit-tested on its own; what only a run can show is that
the DRIVER hands it the EFFECTIVE guardrail declaration. The column exists so BI
can read the rule a persisted verdict was decided under, and the rule a run
applies is the project's whenever the experiment is silent — writing the raw
(NULL) experiment field would claim "written before 0.11.0" for every
experiment that inherits.
"""

from __future__ import annotations

from datetime import datetime

from synthetic_ab import METRICS, PROJECT, SyntheticWarehouse, seed_all_events, seed_cohort

from abkit.config import ExperimentConfig, ProjectConfig
from abkit.database.internal_tables import InternalTablesManager
from abkit.pipeline import PipelineStep, run_experiment
from abkit.pipeline.readout_snapshot import readout_config_id


def _experiment(**overrides) -> ExperimentConfig:
    payload: dict = {
        "name": "catalog",
        "start_ts": "2024-07-01",
        "horizon_ts": "2024-07-09",
        "unit_key": "user_id",
        "assignment": {
            "query": "SELECT user_id, variant, exposure_ts FROM assignments",
            "variants": ["control", "treatment"],
            "expected_split": {"control": 0.5, "treatment": 0.5},
        },
        "comparisons": [
            {"metric": "arpu", "is_main_metric": True, "method": {"name": "t-test"}},
            {"metric": "ctr", "is_guardrail": True, "method": {"name": "ratio-delta"}},
        ],
    }
    payload.update(overrides)
    return ExperimentConfig.model_validate(payload)


def _catalog_row(experiment: ExperimentConfig, project: ProjectConfig) -> dict:
    warehouse = SyntheticWarehouse()
    tables = InternalTablesManager(warehouse)
    # readout-only: lock, catalog upsert, READOUT — the catalog write is all
    # this test needs, and the path takes no cohort
    outcome = run_experiment(
        experiment, METRICS, project, warehouse, tables, steps=[PipelineStep.READOUT]
    )
    assert outcome.status == "completed", outcome.error
    row = tables.get_experiment("catalog")
    assert row is not None
    return row


def test_the_project_guardrail_declaration_reaches_the_column():
    project = PROJECT.model_copy(
        update={
            "statistics": PROJECT.statistics.model_copy(update={"guardrail_correction": "none"})
        }
    )
    assert _catalog_row(_experiment(), project)["guardrail_correction"] == "none"


def test_an_experiment_override_wins_over_the_project():
    project = PROJECT.model_copy(
        update={
            "statistics": PROJECT.statistics.model_copy(update={"guardrail_correction": "none"})
        }
    )
    row = _catalog_row(_experiment(guardrail_correction="inherit"), project)
    assert row["guardrail_correction"] == "inherit"


def test_the_catalog_identity_says_whether_the_snapshot_follows_it():
    """The catalog is upserted on EVERY run, the snapshot only by the `readout`
    step — so a knob edit followed by a run without that step leaves the
    catalog describing rules `_ab_readouts` was not decided under. The
    identity column is how a BI reader sees that (review finding, reproduced)."""
    warehouse = SyntheticWarehouse()
    seed_cohort(warehouse)
    seed_all_events(warehouse, days=8)
    tables = InternalTablesManager(warehouse)
    now = datetime(2024, 7, 20)

    def run(experiment, **kwargs):
        outcome = run_experiment(
            experiment, METRICS, PROJECT, warehouse, tables, now_utc=now, **kwargs
        )
        assert outcome.status == "completed", outcome.error
        return tables.get_experiment("catalog")["readout_config_id"]

    def snapshot_ids() -> set[str]:
        readouts, _ = tables.load_readout_snapshot("catalog")
        return {row["readout_config_id"] for row in readouts}

    first = _experiment()
    catalog_id = run(first)
    assert catalog_id == readout_config_id(first, PROJECT)
    assert snapshot_ids() == {catalog_id}  # non-empty: the run wrote a snapshot

    edited = _experiment(readout={"stabilization_days": 2.0})
    skipped_id = run(edited, steps=[PipelineStep.LOAD, PipelineStep.COMPUTE])
    assert skipped_id != catalog_id
    assert snapshot_ids() == {catalog_id}  # stale, and now visibly so

    assert run(edited, steps=[PipelineStep.READOUT]) == skipped_id
    assert snapshot_ids() == {skipped_id}

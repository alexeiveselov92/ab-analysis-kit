"""m18 RO-3 — the readout's inputs in ``_ab_experiments``, through a real run.

``catalog_record`` is unit-tested on its own; what only a run can show is that
the DRIVER hands it the EFFECTIVE guardrail declaration. The column exists so BI
can read the rule a persisted verdict was decided under, and the rule a run
applies is the project's whenever the experiment is silent — writing the raw
(NULL) experiment field would claim "written before 0.11.0" for every
experiment that inherits.
"""

from __future__ import annotations

from synthetic_ab import METRICS, PROJECT, SyntheticWarehouse

from abkit.config import ExperimentConfig, ProjectConfig
from abkit.database.internal_tables import InternalTablesManager
from abkit.pipeline import PipelineStep, run_experiment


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

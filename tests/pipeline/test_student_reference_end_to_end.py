"""m15 MTH-1 — ``reference: student`` through the real pipeline and the readout.

The unit tests prove the estimator against scipy; this proves the ROW: a persisted
series under the option is a new identity, wider than its normal twin at every
look, with the same effect, and the readout reads it like any other series.
"""

from __future__ import annotations

import math

from synthetic_ab import (
    PROJECT,
    SyntheticWarehouse,
    make_experiment,
    persisted,
    run_pipeline,
    seed_all_events,
    seed_cohort,
)

from abkit.database.internal_tables import InternalTablesManager
from abkit.pipeline.readout import evaluate

NORMAL = {"name": "t-test", "params": {"test_type": "absolute"}}
STUDENT = {"name": "t-test", "params": {"test_type": "absolute", "reference": "student"}}


def _series(method, name):
    warehouse = SyntheticWarehouse()
    seed_cohort(warehouse)
    seed_all_events(warehouse)
    tables = InternalTablesManager(warehouse)
    experiment = make_experiment(name, "arpu", method, min_effect=0.001)
    run_pipeline(warehouse, tables, experiment)
    return experiment, tables, persisted(tables, experiment, "arpu")


def test_a_student_series_is_wider_than_its_normal_twin_at_every_look():
    _, _, normal = _series(NORMAL, "normal_exp")
    experiment, tables, student = _series(STUDENT, "student_exp")
    assert normal and normal.keys() == student.keys()
    for key, row in student.items():
        twin = normal[key]
        assert row["method_config_id"] != twin["method_config_id"]
        assert row["effect"] == twin["effect"]
        assert math.isfinite(row["left_bound"]) and math.isfinite(row["right_bound"])
        # strictly wider: a run that silently took the normal branch would tie
        assert row["right_bound"] - row["left_bound"] > twin["right_bound"] - twin["left_bound"]
        assert row["pvalue"] > twin["pvalue"]

    readout = evaluate(experiment, tables.load_results(experiment.name), project=PROJECT)
    assert readout.verdicts and all(v.verdict for v in readout.verdicts)

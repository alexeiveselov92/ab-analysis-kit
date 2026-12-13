"""m15 MTH-2 — ``mann-whitney`` through the real pipeline, the readout and explore.

A sample-only method was only ever a bootstrap; this proves a SEEDLESS one runs
end to end: rows persist, the readout reads them, and explore's switch to it
recomputes over the cached units (Tier S) and reproduces the persisted rows.
"""

from __future__ import annotations

import math

import pytest
from synthetic_ab import (
    PROJECT,
    SyntheticWarehouse,
    assert_close,
    build_engine,
    make_experiment,
    persisted,
    run_pipeline,
    seed_all_events,
    seed_cohort,
)

from abkit.database.internal_tables import InternalTablesManager
from abkit.pipeline.readout import evaluate
from abkit.tuning.recompute import KnobState

RANK = {"name": "mann-whitney", "params": {}}


@pytest.fixture
def ran():
    warehouse = SyntheticWarehouse()
    seed_cohort(warehouse)
    seed_all_events(warehouse)
    tables = InternalTablesManager(warehouse)
    experiment = make_experiment("rank_exp", "arpu", RANK, min_effect=0.001)
    run_pipeline(warehouse, tables, experiment)
    return warehouse, tables, experiment


def test_a_rank_series_persists_and_reads(ran):
    _, tables, experiment = ran
    rows = persisted(tables, experiment, "arpu")
    assert rows
    for row in rows.values():
        assert row["method_name"] == "mann-whitney"
        assert -1.0 <= row["effect"] <= 1.0  # Cliff's δ, not a lift
        assert math.isfinite(row["pvalue"])
        excludes = row["left_bound"] > 0 or row["right_bound"] < 0
        assert excludes == (row["pvalue"] < row["alpha"])
    readout = evaluate(experiment, tables.load_results(experiment.name), project=PROJECT)
    assert readout.verdicts and all(v.verdict for v in readout.verdicts)


def test_explore_recomputes_a_rank_method_from_the_cached_units(ran):
    """Tier S, never Tier E: under the retired seed proxy a seedless method was
    'closed form' and explore tried to rebuild it from moments."""
    warehouse, tables, experiment = ran
    engine = build_engine(warehouse, tables, experiment)
    result = engine.recompute("arpu", KnobState("mann-whitney", {}, alpha=0.05))
    assert not result.identity_changed
    baseline = persisted(tables, experiment, "arpu")
    points = result.pairs[0].points
    assert points
    for point in points:
        assert point.tier == "exact"
        row = baseline[("control", "treatment", point.end_ts)]
        for key in ("effect", "left_bound", "right_bound", "pvalue"):
            assert_close(getattr(point, key), row[key], f"{key}@{point.end_ts}")

    # the same knob state with NO cache: moments cannot serve a rank method, so
    # nothing may come back "exact" (a Tier-E attempt would raise, or invent)
    cold = build_engine(warehouse, tables, experiment, with_cache=False)
    cold_points = cold.recompute("arpu", KnobState("mann-whitney", {}, alpha=0.05)).pairs[0].points
    assert cold_points and not any(point.tier == "exact" for point in cold_points)

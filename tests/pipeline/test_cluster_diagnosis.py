"""m15 MTH-4 (D6) — the fraction metric whose units carry several trials.

The synthetic warehouse's ``conversion`` is that metric (2–4 trials a unit per
day), so the diagnosis must fire for it once per run and for nothing else — and
must stay OUT of the persisted rows (D10: a row warning is a persisted cell).
"""

from __future__ import annotations

import numpy as np
from synthetic_ab import (
    SyntheticWarehouse,
    make_experiment,
    persisted,
    run_pipeline,
    seed_all_events,
    seed_cohort,
)

from abkit.database.internal_tables import InternalTablesManager
from abkit.loaders.metric_loader import MetricLoadResult
from abkit.pipeline.analyze import trials_per_unit_note

NEEDLE = "more than one trial"


def _run(metric, method):
    warehouse = SyntheticWarehouse()
    seed_cohort(warehouse)
    seed_all_events(warehouse)
    tables = InternalTablesManager(warehouse)
    experiment = make_experiment("cluster_exp", metric, method)
    return run_pipeline(warehouse, tables, experiment), tables, experiment


def test_a_multi_trial_fraction_metric_is_diagnosed_once():
    outcome, tables, experiment = _run("conversion", {"name": "z-test", "params": {}})
    notes = [w for w in outcome.warnings if NEEDLE in w]
    assert len(notes) == 1
    assert notes[0].startswith("cluster_exp/conversion:")
    assert "ratio-delta" in notes[0] and "type: ratio" in notes[0]
    rows = persisted(tables, experiment, "conversion")
    assert rows and not any(NEEDLE in str(row.get("warnings")) for row in rows.values())


def test_other_metric_kinds_are_not_diagnosed():
    for metric, method in (
        ("arpu", {"name": "t-test", "params": {}}),
        ("ctr", {"name": "ratio-delta", "params": {}}),
    ):
        outcome, _, _ = _run(metric, method)
        assert not any(NEEDLE in w for w in outcome.warnings), metric


def _loaded(nobs):
    nobs = np.asarray(nobs, dtype=float)
    return MetricLoadResult(
        "m",
        {"control": np.arange(nobs.size)},
        {"control": {"count": np.zeros(nobs.size), "nobs": nobs}},
        {"control": None},
    )


def test_one_trial_per_unit_is_silent_and_two_are_not():
    assert trials_per_unit_note("e", "m", "fraction", _loaded([1.0, 1.0, 0.0])) is None
    note = trials_per_unit_note("e", "m", "fraction", _loaded([1.0, 2.0]))
    assert note is not None and "nobs up to 2 per unit" in note
    assert trials_per_unit_note("e", "m", "sample", _loaded([1.0, 2.0])) is None

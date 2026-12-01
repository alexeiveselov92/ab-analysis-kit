"""APP-7a DoD — parity, stated per family (m17 §4, review blocker #7).

Over a frozen ``SyntheticWarehouse``: run the pipeline, ``abk export`` a
cutoff, then ``compare_file`` the file. Every family must reproduce the
PERSISTED row at rel 1e-9 — asserted twice, once through the sidecar's
``reproduces_row`` and once directly against ``_ab_results``, because the
first is computed by the code under test and could agree with itself.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from synthetic_ab import (
    METRICS,
    PROJECT,
    START,
    SyntheticWarehouse,
    assert_close,
    experiment_payload,
    persisted,
    run_pipeline,
    seed_all_events,
    seed_cohort,
)

from abkit.compute.unit_export import export_cutoff
from abkit.config import ExperimentConfig, MetricConfig, ProjectConfig
from abkit.database.internal_tables import InternalTablesManager
from abkit.local import LocalError, compare_file, read_sidecar
from abkit.local.files import read_unit_file


class EnrichedWarehouse(SyntheticWarehouse):
    """Adds an INTEGER stratum (0..10) and an explicit covariate to arpu rows.

    Eleven integer strata on purpose: ``"10" < "2"`` as strings while
    ``10 > 2`` as ints, so a file that lost the stratum's type would reorder
    the categories ``np.unique`` groups by.
    """

    def _aggregate(self, flat, events):
        rows = super()._aggregate(flat, events)
        if "user_revenue" in flat:
            for row in rows:
                idx = int(str(row["user_id"])[1:])
                row["segment"] = idx % 11
                row["prev_usd"] = 1.0 + (idx % 5) * 0.3
        return rows


ARPU_X = MetricConfig.model_validate(
    {
        "name": "arpu_x",
        "type": "sample",
        "columns": {
            "variant": "variant",
            "value": "gross_usd",
            "covariate": "prev_usd",
            "stratum": "segment",
        },
        "query": METRICS["arpu"].query.replace(
            "sum(gross_usd) AS gross_usd", "sum(gross_usd) AS gross_usd"
        ),
    }
)
ALL_METRICS = {**METRICS, "arpu_x": ARPU_X}

FAMILIES = {
    "t-test": ("arpu", {"name": "t-test"}),
    "z-test": ("conversion", {"name": "z-test"}),
    "ratio-delta": ("ctr", {"name": "ratio-delta"}),
    "cuped": ("arpu", {"name": "cuped-t-test", "params": {"covariate_lookback": "7d"}}),
    "stratified": ("arpu_x", {"name": "bootstrap", "params": {"stratify": True, "n_samples": 200}}),
    "bootstrap": ("arpu", {"name": "bootstrap", "params": {"n_samples": 200}}),
    "poisson-bootstrap": ("arpu", {"name": "poisson-bootstrap", "params": {"n_samples": 200}}),
    "post-normed-bootstrap": (
        "arpu_x",
        {"name": "post-normed-bootstrap", "params": {"n_samples": 200}},
    ),
}

FIELDS = ("effect", "pvalue", "left_bound", "right_bound")


def _setup(method, metric, *, three_arms=False, project=PROJECT):
    warehouse = EnrichedWarehouse()
    seed_cohort(warehouse)
    if three_arms:
        for i in range(120):
            warehouse.cohort.append((f"b{i:03d}", "beta", START + timedelta(hours=1)))
    seed_all_events(warehouse)
    tables = InternalTablesManager(warehouse)
    payload = experiment_payload("exp", metric, method)
    if three_arms:
        payload["assignment"]["variants"] = ["beta", "control", "treatment"]
        payload["assignment"]["expected_split"] = {
            "beta": 1 / 3,
            "control": 1 / 3,
            "treatment": 1 / 3,
        }
        payload["assignment"]["control"] = "control"
    experiment = ExperimentConfig.model_validate(payload)
    from synthetic_ab import NOW

    from abkit.pipeline import run_experiment

    outcome = run_experiment(experiment, ALL_METRICS, project, warehouse, tables, now_utc=NOW)
    assert outcome.status == "completed", outcome.error
    return warehouse, tables, experiment


def _export(tmp_path, warehouse, tables, experiment, at=None, name="unit.csv", project=PROJECT):
    comparison = experiment.comparisons[0]
    metric = ALL_METRICS[comparison.metric]
    return export_cutoff(
        warehouse,
        tables,
        experiment,
        comparison,
        metric,
        project,
        tmp_path / name,
        project_root=None,
        at=at,
    )


@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_each_family_reproduces_the_persisted_row(tmp_path, family):
    metric, method = FAMILIES[family]
    warehouse, tables, experiment = _setup(method, metric)
    grid = experiment.grid()
    rows = persisted(tables, experiment, metric)
    for cutoff in (grid.cutoffs[0], grid.cutoffs[-1]):
        out = _export(
            tmp_path, warehouse, tables, experiment, at=cutoff.end_ts, name=f"{family}.csv"
        )
        assert out.certified, out.note
        result = compare_file(out.path)
        assert result.reproduces_row is True, result.reproduces_note
        assert result.exploratory is True and result.decision_valid is False
        for pair in result.pairs:
            row = rows[(pair.name_1, pair.name_2, cutoff.end_ts)]
            assert (pair.size_1, pair.size_2) == (row["size_1"], row["size_2"])
            for field in FIELDS:
                assert_close(getattr(pair, field), row[field], f"{family} {field}")


def test_the_stratum_keeps_its_integer_type(tmp_path):
    metric, method = FAMILIES["stratified"]
    warehouse, tables, experiment = _setup(method, metric)
    out = _export(tmp_path, warehouse, tables, experiment)
    assert read_sidecar(out.path).stratum_type == "int"
    # the same file, its stratum read back as STRINGS, is a different draw
    sidecar = read_sidecar(out.path)
    as_strings = sidecar.to_dict() | {"stratum_type": "str"}
    assert compare_file(out.path, sidecar=as_strings).reproduces_row is False


def test_a_three_arm_declared_control_reproduces_every_pair(tmp_path):
    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu", three_arms=True)
    out = _export(tmp_path, warehouse, tables, experiment)
    result = compare_file(out.path)
    assert result.reproduces_row is True
    assert [(p.name_1, p.name_2) for p in result.pairs] == list(experiment.contrast_pairs())
    assert result.pairs[0].name_1 == "control"


def test_parquet_round_trips_like_csv(tmp_path):
    pytest.importorskip("pyarrow")
    warehouse, tables, experiment = _setup(*reversed(FAMILIES["stratified"]))
    out = _export(tmp_path, warehouse, tables, experiment, name="unit.parquet")
    assert compare_file(out.path).reproduces_row is True


def test_below_min_units_is_withheld_like_the_pipeline(tmp_path):
    project = ProjectConfig.model_validate(
        {"name": "p", "default_profile": "dev", "limits": {"min_units_per_arm": 500}}
    )
    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu", project=project)
    out = _export(tmp_path, warehouse, tables, experiment, project=project)
    result = compare_file(out.path)
    [pair] = result.pairs
    assert pair.withheld and pair.effect is None and pair.pvalue is None
    assert "inference withheld" in pair.warnings[0]
    assert result.reproduces_row is True  # the withheld outcome IS the row


def test_always_valid_is_refused(tmp_path):
    warehouse = EnrichedWarehouse()
    seed_cohort(warehouse)
    seed_all_events(warehouse)
    tables = InternalTablesManager(warehouse)
    payload = experiment_payload("exp", "arpu", {"name": "t-test"}, sequential={"enabled": True})
    experiment = ExperimentConfig.model_validate(payload)
    run_pipeline(warehouse, tables, experiment, metrics=ALL_METRICS)
    with pytest.raises(LocalError, match="always-valid"):
        _export(tmp_path, warehouse, tables, experiment)


def test_live_data_that_moved_claims_no_parity(tmp_path):
    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
    # a late event lands after `abk run` computed the row
    warehouse.events["user_revenue"].append(
        ("t000", "treatment", START + timedelta(hours=30), {"gross_usd": 500.0})
    )
    out = _export(tmp_path, warehouse, tables, experiment)
    assert not out.certified and "no longer reproduces" in out.note
    result = compare_file(out.path)
    assert result.reproduces_row is None


def test_a_tampered_file_is_caught(tmp_path):
    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
    out = _export(tmp_path, warehouse, tables, experiment)
    text = out.path.read_text().splitlines()
    unit, arm, value = text[1].split(",")
    text[1] = ",".join([unit, arm, repr(float(value) + 1.0)])
    out.path.write_text("\n".join(text) + "\n")
    assert compare_file(out.path).reproduces_row is False


def test_the_file_is_in_canonical_unit_order(tmp_path):
    warehouse, tables, experiment = _setup({"name": "t-test"}, "arpu")
    warehouse.shuffled = True
    out = _export(tmp_path, warehouse, tables, experiment)
    unit_file = read_unit_file(out.path)
    for arm in ("control", "treatment"):
        units = [
            u
            for u, v in zip(unit_file.columns["unit"], unit_file.columns["variant"], strict=True)
            if v == arm
        ]
        assert units == sorted(units)

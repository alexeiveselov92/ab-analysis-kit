"""Planning on an audience (0.13.0): the people a change reaches, read in the warehouse.

Runs the scaffolded project over a REAL SQL engine (``sqlite_warehouse``), so
the aggregates abkit wraps around a metric and the cumulative inflow query
actually execute. Every expected number is computed here in Python from the
seed rows themselves — never from abkit — so a wrong join, a lost exposure
filter, a double-counted return visit or a wrong covariate window moves a
number the test owns.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import numpy as np
import pytest
from click.testing import CliRunner
from sqlite_warehouse import SqliteWarehouse

from abkit.cli.commands._context import load_project_context
from abkit.cli.main import cli
from abkit.config import load_audiences
from abkit.planning.draft import DraftComparison, DraftExperiment, draft_yaml, plan_draft
from abkit.planning.plan import PlanningError, PlanOptions, plan_experiment, validate_options
from abkit.planning.sizing import ArrivalCurve
from tests.e2e.test_first_run import USERS, _seed_rows

runner = CliRunner()
CR, ARPU = "example_signup_cr", "example_arpu"
WINDOW_START = datetime(2024, 7, 1)
DAYS = 14

AUDIENCE_YML = """\
name: screen_viewers
description: Opened the new screen
owner: growth
tags: [checkout]
sql: |
  SELECT user_id AS unit_id, event_time AS entry_ts
  FROM {{ data_database }}.example_screen_views
  WHERE event_time >= '{{ ab_start_ts }}' AND event_time < '{{ ab_end_ts }}'
"""


def _entry_day(idx: int) -> int | None:
    """Two thirds of the users open the screen, first on day idx % 10."""
    return None if idx % 3 == 0 else idx % 10


#: Entrants with no metric rows at all (opened the screen, never signed up or
#: paid): the inflow counts them, the metrics never see them, so the plan must
#: scale the inflow to the units a metric measures.
GHOSTS = 200


def _entries() -> list[tuple[str, int]]:
    """(unit, first entry day) for everyone who opens the screen."""
    real = [(f"user_{i}", _entry_day(i)) for i in range(USERS) if _entry_day(i) is not None]
    return real + [(f"ghost_{k}", k % 10) for k in range(GHOSTS)]  # type: ignore[misc]


def _screen_views():
    for unit, first in _entries():
        # a return visit two days later: the inflow must count the person once
        for day in (first, first + 2):
            if day < DAYS:
                when = WINDOW_START + timedelta(days=day, hours=9)
                yield unit, when.strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    root = tmp_path / "demo"
    (root / "audiences").mkdir()
    (root / "audiences" / "screen_viewers.yml").write_text(AUDIENCE_YML)
    monkeypatch.chdir(root)
    warehouse = SqliteWarehouse()
    warehouse.load(
        "example_signup_events",
        ["user_id", "event_date", "event_time", "signed_up", "gross_usd"],
        [
            (
                f"user_{idx}",
                when.strftime("%Y-%m-%d"),
                when.strftime("%Y-%m-%d %H:%M:%S"),
                signed_up,
                gross,
            )
            for idx, when, signed_up, gross in _seed_rows()
        ],
    )
    warehouse.load("example_screen_views", ["user_id", "event_time"], list(_screen_views()))
    context = load_project_context()
    audiences, problems = load_audiences(root)
    assert problems == []
    yield context, warehouse, audiences
    warehouse.close()


def _draft(**changes) -> DraftExperiment:
    fields = {
        "name": "screen_test",
        "variants": ["control", "treatment"],
        "expected_split": {"control": 0.5, "treatment": 0.5},
        "timezone": "UTC",
        "start_ts": date(2024, 7, 15),
        "duration_days": DAYS,
        "cadence": "1d",
        "alpha": 0.05,
        "correction": "bonferroni",
        "comparisons": [
            DraftComparison(metric=CR, is_main_metric=True),
            DraftComparison(
                metric=ARPU,
                method={
                    "name": "cuped-t-test",
                    "params": {"test_type": "relative", "covariate_lookback": "14d"},
                },
            ),
        ],
        "audience": "screen_viewers",
    }
    fields.update(changes)
    return DraftExperiment(**fields)


def _plan(context, warehouse, audiences, draft, **options):
    return plan_draft(
        draft,
        project=context.project,
        project_root=context.root,
        metrics_by_name=context.metrics_by_name,
        manager=warehouse,
        options=PlanOptions(mde=0.1, **options),
        audiences_by_name=audiences,
    ).to_dict()


def _expected():
    """Per audience member, from the seed rows: CR, revenue since entry, pre-period revenue."""
    signed: dict[int, int] = {}
    revenue: dict[int, float] = {}
    before: dict[int, float] = {}
    pre_start = WINDOW_START - timedelta(days=14)
    for idx, when, signed_up, gross in _seed_rows():
        day = _entry_day(idx)
        if day is None:
            continue
        if pre_start <= when < WINDOW_START:
            before[idx] = before.get(idx, 0.0) + gross
        entry = WINDOW_START + timedelta(days=day, hours=9)
        if entry <= when < WINDOW_START + timedelta(days=DAYS):
            signed[idx] = max(signed.get(idx, 0), signed_up)
            revenue[idx] = revenue.get(idx, 0.0) + gross
    members = sorted(revenue)
    value = np.array([revenue[i] for i in members])
    covariate = np.array([before.get(i, 0.0) for i in members])
    return {
        "units": len(members),
        "cr": sum(signed[i] for i in members) / len(members),
        "mean": value.mean(),
        "std": value.std(),
        "corr": float(np.corrcoef(value, covariate)[0, 1]),
    }


class TestAudiencePlan:
    def test_the_baseline_is_the_audience_measured_from_entry(self, project):
        context, warehouse, audiences = project
        reply = _plan(context, warehouse, audiences, _draft())
        expected = _expected()
        assert expected["units"] < USERS  # a real subset, or the test proves nothing
        cr, arpu = reply["comparisons"]
        assert cr["baseline"]["value"] == pytest.approx(expected["cr"], rel=1e-12)
        assert cr["baseline"]["n"] == expected["units"]
        assert arpu["baseline"]["value"] == pytest.approx(expected["mean"], rel=1e-12)
        assert arpu["baseline"]["std"] == pytest.approx(expected["std"], rel=1e-9)
        # CUPED: the correlation with the same people's revenue BEFORE the window
        assert arpu["baseline"]["corr"] == pytest.approx(expected["corr"], rel=1e-9)
        assert "audience screen_viewers" in arpu["baseline"]["source"]
        # aggregates only: no query returns a row per unit
        assert all("COUNT(*) AS n_rows" in q or "_abk_first" in q for q in warehouse.queries)

    def test_the_traffic_is_the_measured_inflow_day_by_day(self, project):
        context, warehouse, audiences = project
        reply = _plan(context, warehouse, audiences, _draft())
        inflow = reply["comparisons"][0]["runtime"]["inflow"]
        # entered by the end of day j = first view on a day < j; the return visit
        # two days later is the same person and must not count twice
        days = [day for _unit, day in _entries()]
        # ...scaled to the entrants the metric measures: required-N counts units
        # with metric rows, and the macro drops an entrant with none after entry
        coverage = _expected()["units"] / len(days)
        assert coverage < 1.0  # the ghosts make the scaling observable
        expected = [0.5 * coverage * sum(d < j for d in days) for j in range(1, DAYS + 1)]
        assert inflow["cumulative_control"] == pytest.approx(expected, rel=1e-12)
        runtime = reply["comparisons"][0]["runtime"]
        curve = ArrivalCurve(tuple(expected), "x")
        assert runtime["days_to_required_n"] == pytest.approx(
            curve.days_for(reply["comparisons"][0]["required_n_control"]), rel=1e-12
        )

    def test_a_share_scales_the_inflow(self, project):
        context, warehouse, audiences = project
        whole = _plan(context, warehouse, audiences, _draft())
        third = _plan(context, warehouse, audiences, _draft(traffic_share=0.3))
        full = whole["comparisons"][0]["runtime"]["inflow"]["cumulative_control"]
        part = third["comparisons"][0]["runtime"]["inflow"]["cumulative_control"]
        assert part == pytest.approx([v * 0.3 for v in full], rel=1e-12)
        assert "30% of them reached" in third["comparisons"][0]["runtime"]["rate_source"]

    def test_the_draft_names_its_audience(self, project):
        context, _warehouse, audiences = project
        text = draft_yaml(_draft(), project=context.project, metrics=context.metrics_by_name)
        assert "audience: screen_viewers" in text

    def test_an_unknown_audience_is_refused_not_replaced(self, project):
        context, warehouse, audiences = project
        with pytest.raises((PlanningError, ValueError), match="nobody_here"):
            _plan(context, warehouse, audiences, _draft(audience="nobody_here"))

    def test_a_share_that_would_change_nothing_is_refused(self, project):
        context, warehouse, audiences = project
        experiment = context.experiments[0][1]
        with pytest.raises(PlanningError, match="planned without one"):
            plan_experiment(
                experiment,
                project=context.project,
                project_root=context.root,
                metrics_by_name=context.metrics_by_name,
                manager=warehouse,
                options=PlanOptions(mde=0.1, from_history="14d", audience="all", traffic_share=0.3),
                audiences_by_name=audiences,
            )
        with pytest.raises(PlanningError, match="--arrival-rate"):
            validate_options(PlanOptions(traffic_share=0.3, arrival_rate=1000.0))

    def test_the_inflow_counts_only_entrants_the_metric_measures(self, project, tmp_path):
        context, warehouse, audiences = project
        reply = _plan(context, warehouse, audiences, _draft())
        # Two thirds of the entrants have metric rows: required-N counts those,
        # so the inflow must too — read off every entrant, the run time came out
        # 1.5x too short.
        runtime = reply["comparisons"][0]["runtime"]
        coverage = _expected()["units"] / len(_entries())
        assert f"{coverage:.0%} of them with {CR} data" in runtime["rate_source"]
        assert runtime["inflow"]["cumulative_control"][-1] == pytest.approx(
            0.5 * _expected()["units"], rel=1e-12
        )

    def test_a_share_beside_an_arrival_rate_is_refused_in_a_draft(self, project):
        context, warehouse, audiences = project
        with pytest.raises(PlanningError, match="traffic_share"):
            _plan(
                context,
                warehouse,
                audiences,
                _draft(audience=None, from_history=True, traffic_share=0.3),
                arrival_rate=500.0,
            )

    def test_a_broken_audience_sql_is_a_refusal_naming_it(self, project):
        context, warehouse, audiences = project
        broken = audiences["screen_viewers"].model_copy(
            update={"query": "SELECT nope FROM {{ data_database }}.no_such_table"}
        )
        with pytest.raises(PlanningError, match="audience screen_viewers"):
            _plan(context, warehouse, {"screen_viewers": broken}, _draft())

    def test_all_is_not_an_audience_name(self):
        from abkit.config.audience_config import AudienceConfig

        with pytest.raises(ValueError, match="reserved"):
            AudienceConfig(name="all", sql="SELECT 1")


class TestArrivalCurve:
    def test_days_interpolate_and_extrapolate_at_the_tail_rate(self):
        curve = ArrivalCurve((10.0, 30.0, 40.0, 50.0), "x")
        assert curve.days_for(20.0) == pytest.approx(1.5)
        assert curve.days_for(30.0) == pytest.approx(2.0)
        # past the window: the mean NEW units a day over the last (≤7) days,
        # never day 1 — it enrols the regulars all at once
        assert curve.tail_rate == pytest.approx(40 / 3)
        assert curve.days_for(70.0) == pytest.approx(4 + 20 / (40 / 3))

    def test_a_curve_that_stopped_growing_never_reaches_more(self):
        assert math.isinf(ArrivalCurve((5.0, 5.0), "x").days_for(6.0))
        assert ArrivalCurve((), "x").days_for(1.0) is None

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
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest
from click.testing import CliRunner
from sqlite_warehouse import SqliteWarehouse

from abkit.cli.commands._context import load_project_context
from abkit.cli.main import cli
from abkit.config import load_audiences
from abkit.config.experiment_config import TrafficForecast
from abkit.planning.draft import (
    DraftComparison,
    DraftExperiment,
    build_draft_config,
    draft_yaml,
    plan_draft,
)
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


def _expected(days: int = DAYS):
    """Per audience member, from the seed rows: CR, revenue since entry, pre-period revenue.

    The window is ``[WINDOW_START, WINDOW_START + days)``; a member first entered in it.
    """
    signed: dict[int, int] = {}
    revenue: dict[int, float] = {}
    before: dict[int, float] = {}
    pre_start = WINDOW_START - timedelta(days=14)
    for idx, when, signed_up, gross in _seed_rows():
        day = _entry_day(idx)
        if day is None or day >= days:
            continue
        if pre_start <= when < WINDOW_START:
            before[idx] = before.get(idx, 0.0) + gross
        entry = WINDOW_START + timedelta(days=day, hours=9)
        if entry <= when < WINDOW_START + timedelta(days=days):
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
        with pytest.raises(PlanningError, match="planned on neither"):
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
            validate_options(PlanOptions(arrival_rate=1000.0, forecast=TrafficForecast(per_day=5)))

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

    def test_a_share_scales_a_typed_rate(self, project):
        context, warehouse, audiences = project
        reply = _plan(
            context,
            warehouse,
            audiences,
            _draft(audience=None, from_history=True, traffic_share=0.3),
            arrival_rate=500.0,
        )
        runtime = reply["comparisons"][0]["runtime"]
        assert runtime["rate_control_per_day"] == pytest.approx(500.0 * 0.3 * 0.5, rel=1e-12)
        assert "30% reached" in runtime["rate_source"]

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


class TestForecast:
    """People a plan expects when history is not the answer (a campaign, a market)."""

    def _cr(self, project, **changes):
        context, warehouse, audiences = project
        return _plan(context, warehouse, audiences, _draft(**changes))["comparisons"][0]

    def test_a_batch_answers_enough_people_in_people(self, project):
        coverage = _expected()["units"] / len(_entries())
        short = self._cr(
            project, forecast={"total": 50, "days": 5, "note": "a campaign"}, traffic_share=0.6
        )
        # people who must COME: required control units ÷ (arm × reached × with data)
        needed = short["required_n_control"] / (0.5 * 0.6 * coverage)
        assert short["people_needed"] == pytest.approx(needed, rel=1e-12)
        assert short["people_short"] == pytest.approx(needed - 50, rel=1e-12)
        assert short["runtime"]["days_to_required_n"] == "inf"
        assert short["fits_horizon"] is False
        assert "a campaign" in short["runtime"]["rate_source"]
        assert any("stop coming after day 5" in note for note in short["notes"])
        plenty = self._cr(project, forecast={"total": 10 * math.ceil(needed), "days": 5})
        assert plenty["people_short"] == 0.0
        assert 0 < plenty["runtime"]["days_to_required_n"] <= 5

    def test_the_slider_curve_answers_people_too(self, project):
        from abkit.planning.plan import tradeoff_curve

        context, warehouse, audiences = project
        result = plan_draft(
            _draft(forecast={"total": 50, "days": 5}),
            project=context.project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
            options=PlanOptions(mde=0.1),
            audiences_by_name=audiences,
        )
        line = result.plan.comparisons[0]
        (point,) = tradeoff_curve(line, [0.1])
        # the curve's point at the plan's own target is the plan's own answer
        needed = result.to_dict()["comparisons"][0]["people_needed"]
        assert point["people_needed"] == pytest.approx(needed, rel=1e-12)
        # and `abk plan` prints the same answer in words
        from abkit.cli.commands.plan import _supply_lines

        (line_text,) = _supply_lines(line)
        assert f"{math.ceil(needed):,} must come, the forecast brings 50" in line_text
        assert f"about {math.ceil(needed - 50):,} more needed" in line_text

    def test_the_window_must_have_closed_in_the_experiments_zone(self, project):
        from abkit.planning.plan import _history_anchor

        today = datetime.now(timezone.utc).date()
        from types import SimpleNamespace

        far_east = SimpleNamespace(timezone="Pacific/Kiritimati")
        far_west = SimpleNamespace(timezone="Pacific/Pago_Pago")
        # UTC+14: today's local midnight has passed by now, whatever the UTC hour
        assert _history_anchor(far_east, None, today).start_ts <= datetime.utcnow()
        # UTC-11: tomorrow's local midnight is still ahead in UTC
        with pytest.raises(PlanningError, match="in the future in Pacific/Pago_Pago"):
            _history_anchor(far_west, None, today + timedelta(days=1))

    def test_the_cli_refuses_a_forecast_without_its_total(self, project):
        out = runner.invoke(
            cli, ["plan", "--select", "example_signup_test", "--forecast-days", "3"]
        )
        assert out.exit_code == 2 and "pass it too" in out.output
        out = runner.invoke(
            cli, ["plan", "--select", "example_signup_test", "--forecast-total", "900"]
        )
        assert out.exit_code == 2 and "needs days" in out.output

    def test_a_steady_forecast_is_a_rate_scaled_like_the_inflow(self, project):
        coverage = _expected()["units"] / len(_entries())
        cr = self._cr(project, forecast={"per_day": 400}, traffic_share=0.5)
        runtime = cr["runtime"]
        assert runtime["rate_control_per_day"] == pytest.approx(
            400 * 0.5 * 0.5 * coverage, rel=1e-12
        )
        assert cr["people_needed"] is None  # a flow that keeps coming has no shortfall

    def test_the_forecast_is_saved_and_reused_before_launch(self, project):
        context, warehouse, audiences = project
        text = draft_yaml(
            _draft(forecast={"total": 900, "days": 3}),
            project=context.project,
            metrics=context.metrics_by_name,
        )
        assert "forecast:" in text and "total: 900" in text
        # the experiment the draft becomes carries the forecast, and a pre-launch
        # plan of it (a history read, no traffic stated) uses it by default
        experiment = build_draft_config(
            _draft(forecast={"total": 900, "days": 3}),
            project=context.project,
            metrics=context.metrics_by_name,
            audiences=audiences,
        )
        assert experiment.forecast is not None and experiment.forecast.total == 900
        reply = plan_experiment(
            experiment,
            project=context.project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
            options=PlanOptions(mde=0.1, from_history="14d"),
            audiences_by_name=audiences,
        ).to_dict()
        sized = [c for c in reply["comparisons"] if c["runtime"] is not None]
        assert sized, [c["refused"] for c in reply["comparisons"]]
        assert all("forecast: 900 over 3 days" in c["runtime"]["rate_source"] for c in sized)

    def test_numbers_from_another_period(self, project):
        """A window ending at history_until, not at the start: a past campaign."""
        expected = _expected(days=7)
        assert expected["units"] != _expected()["units"]  # a different window, really
        context, warehouse, audiences = project
        reply = _plan(
            context,
            warehouse,
            audiences,
            _draft(duration_days=7, history_until=WINDOW_START.date() + timedelta(days=7)),
        )
        cr, arpu = reply["comparisons"]
        assert cr["baseline"]["value"] == pytest.approx(expected["cr"], rel=1e-12)
        assert arpu["baseline"]["value"] == pytest.approx(expected["mean"], rel=1e-12)
        assert arpu["baseline"]["corr"] == pytest.approx(expected["corr"], rel=1e-9)
        assert "2024-07-08" in cr["baseline"]["source"]

    def test_a_future_window_and_two_traffic_figures_are_refused(self, project):
        context, warehouse, audiences = project
        with pytest.raises(PlanningError, match="in the future"):
            _plan(context, warehouse, audiences, _draft(history_until=date(2999, 1, 1)))
        with pytest.raises(ValueError, match="not both"):
            _draft(forecast={"per_day": 5}, traffic_per_day=5)
        with pytest.raises(ValueError, match="needs days"):
            _draft(forecast={"total": 5})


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


class TestMaturity:
    """A metric read days after entry: the run time adds its maturity_days."""

    def test_every_day_count_adds_the_metrics_maturity(self, project):
        from abkit.cli.commands.plan import _runtime_lines
        from abkit.planning.plan import tradeoff_curve

        context, warehouse, audiences = project
        draft = _draft(forecast={"per_day": 40})

        def run(metrics):
            return plan_draft(
                draft,
                project=context.project,
                project_root=context.root,
                metrics_by_name=metrics,
                manager=warehouse,
                options=PlanOptions(mde=0.1),
                audiences_by_name=audiences,
            )

        plain = run(context.metrics_by_name)
        matured = dict(context.metrics_by_name)
        matured[CR] = matured[CR].model_copy(update={"maturity_days": 7})
        aged = run(matured)
        base, late = plain.plan.comparisons[0], aged.plan.comparisons[0]
        days = base.runtime.days_to_required_n
        assert math.isfinite(days)
        assert late.runtime.days_to_required_n == pytest.approx(days + 7, rel=1e-12)
        assert late.runtime.maturity_days == 7
        (p0,), (p1,) = tradeoff_curve(base, [0.1]), tradeoff_curve(late, [0.1])
        assert p1["days"] == pytest.approx(p0["days"] + 7, rel=1e-12)
        assert any("includes the 7 days" in n for n in late.notes)
        assert "(incl. 7d to mature)" in _runtime_lines(late.runtime)[0]
        # the metric without a declaration is untouched
        assert aged.plan.comparisons[1].runtime.maturity_days == 0


class TestTrafficCheck:
    """After launch: the cohort against the forecast that was saved."""

    START = datetime(2024, 7, 15)

    def _looks(self, *pairs):
        return [(self.START + timedelta(days=d), n) for d, n in pairs]

    def test_a_batch_behind_says_how_far_and_what_it_means(self):
        from abkit.config.experiment_config import TrafficForecast
        from abkit.planning.forecast_check import check_forecast

        forecast = TrafficForecast(total=20_000, days=5, share=0.5, note="a campaign")
        mid = check_forecast(forecast, self.START, self._looks((1, 1_000), (2, 2_800)))
        # expected after the share, evenly over the 5 days: 10 000 × 2/5
        assert mid.latest.expected == pytest.approx(4_000)
        assert (mid.status, mid.latest.came) == ("behind", 2_800)
        assert "By day 2: 2,800 came of the 4,000 forecast (70%)" in mid.words
        assert "in about 7.1 days instead of 5" in mid.words
        over = check_forecast(forecast, self.START, self._looks((5, 7_000), (7, 7_200)))
        assert over.latest.expected == pytest.approx(10_000)  # it stops after day 5
        assert "2,800 people never came" in over.words

    def test_on_track_ahead_and_too_early(self):
        from abkit.config.experiment_config import TrafficForecast
        from abkit.planning.forecast_check import check_forecast

        steady = TrafficForecast(per_day=1_000)
        assert check_forecast(steady, self.START, self._looks((3, 3_200))).status == "on_track"
        assert check_forecast(steady, self.START, self._looks((3, 3_500))).status == "ahead"
        early = check_forecast(steady, self.START, [(self.START + timedelta(hours=6), 90)])
        assert early.status == "too_early" and "6 hours" in early.words
        assert check_forecast(steady, self.START, []).status == "no_looks"
        slow = check_forecast(steady, self.START, self._looks((4, 2_000)))
        assert "500 a day against the 1,000 forecast" in slow.words

    def test_a_draft_saves_the_share_with_its_forecast(self, project):
        context, warehouse, audiences = project
        draft = _draft(forecast={"total": 900, "days": 3}, traffic_share=0.4)
        result = _plan(context, warehouse, audiences, draft)
        assert result["comparisons"][0]["people_needed"] is not None
        data = draft.config_data(context.project, context.metrics_by_name)
        assert data["forecast"] == {"total": 900.0, "days": 3, "share": 0.4}
        # the saved share is what a later plan of the experiment uses
        experiment = build_draft_config(
            draft, project=context.project, metrics=context.metrics_by_name, audiences=audiences
        )
        assert experiment.forecast.share == 0.4
        # ...and a later plan of the experiment uses it: the same people as the draft's
        replanned = plan_experiment(
            experiment,
            project=context.project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
            options=PlanOptions(mde=0.1, from_history=f"{DAYS}d"),
            audiences_by_name=audiences,
        ).to_dict()["comparisons"][0]
        assert replanned["people_needed"] == pytest.approx(
            result["comparisons"][0]["people_needed"], rel=1e-12
        )
        # ...and a RESTATED forecast (same people, no share) keeps the saved share
        restated = plan_experiment(
            experiment,
            project=context.project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
            options=PlanOptions(
                mde=0.1, from_history=f"{DAYS}d", forecast=TrafficForecast(total=900, days=3)
            ),
            audiences_by_name=audiences,
        ).to_dict()["comparisons"][0]
        assert restated["people_needed"] == pytest.approx(replanned["people_needed"], rel=1e-12)

    def test_the_read_sums_every_arm_per_look(self):
        from types import SimpleNamespace

        from abkit.config.experiment_config import TrafficForecast
        from abkit.control import reads

        looks = [
            {"end_ts": self.START + timedelta(days=2), "variant": arm, "units": n}
            for arm, n in (("control", 1_400), ("treatment", 1_400))
        ]

        class Tables:
            def cohort_looks_table_exists(self):
                return True

            def load_cohort_looks(self, name):
                return looks

        class Pool:
            def checkout(self, wait):
                from contextlib import nullcontext

                return nullcontext(SimpleNamespace(tables=Tables()))

        experiment = SimpleNamespace(
            name="screen_test",
            forecast=TrafficForecast(total=20_000, days=5, share=0.5),
            grid=lambda: SimpleNamespace(start_ts=self.START),
        )
        handle = SimpleNamespace(require_pool=Pool, pool_wait=False)
        original = reads._experiment
        reads._experiment = lambda h, n: experiment
        try:
            reply = reads.get_traffic_check(handle, "screen_test")
        finally:
            reads._experiment = original
        check = reply["check"]
        assert (check["came"], check["expected"], check["status"]) == (2_800, 4_000.0, "behind")
        experiment.forecast = None
        reads._experiment = lambda h, n: experiment
        try:
            assert reads.get_traffic_check(handle, "screen_test")["check"] is None
        finally:
            reads._experiment = original

    def test_abk_run_prints_the_check_and_never_fails_on_it(self):
        from types import SimpleNamespace

        from abkit.cli.commands.run import _traffic_line
        from abkit.config.experiment_config import TrafficForecast

        experiment = SimpleNamespace(
            name="screen_test",
            forecast=TrafficForecast(per_day=1_000),
            grid=lambda: SimpleNamespace(start_ts=self.START),
        )
        rows = [{"end_ts": self.START + timedelta(days=3), "units": 1_600}] * 2
        tables = SimpleNamespace(
            cohort_looks_table_exists=lambda: True, load_cohort_looks=lambda n: rows
        )
        assert _traffic_line(experiment, lambda: tables) == (
            "traffic: By day 3: 3,200 came of the 3,000 forecast — as planned."
        )

        def broken():
            raise ConnectionError("warehouse down")

        assert _traffic_line(experiment, broken) == "traffic: not read (ConnectionError)"
        assert _traffic_line(SimpleNamespace(forecast=None), broken) is None

    def test_a_restated_forecast_keeps_the_saved_share_and_a_draft_saves_what_it_used(self):
        from abkit.config.experiment_config import TrafficForecast
        from abkit.planning.draft import DraftExperiment

        draft = DraftExperiment.model_construct(
            forecast=TrafficForecast(total=10_000, days=5, share=0.5), traffic_share=1.0
        )
        assert "share" not in DraftExperiment._saved_forecast(draft)
        draft = DraftExperiment.model_construct(
            forecast=TrafficForecast(total=10_000, days=5, share=0.5), traffic_share=0.3
        )
        assert DraftExperiment._saved_forecast(draft)["share"] == 0.3

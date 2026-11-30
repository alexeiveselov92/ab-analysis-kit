"""The planning API (m17 APP-2): ``plan_experiment``, ``plan_draft``, candidates, ``--json``.

Runs over the ``abk init`` scaffold and the in-memory seed mirror, like the CLI
tests. The text output is pinned separately (``tests/cli/test_plan_golden.py``).
"""

from __future__ import annotations

import ast
import json
from datetime import date, datetime
from pathlib import Path

import pytest
from click.testing import CliRunner

import abkit.config.profile as profile_mod
import abkit.planning
from abkit.cli.commands._context import load_project_context
from abkit.cli.main import cli
from abkit.config import select_experiments
from abkit.config.experiment_config import UNFILLED_ASSIGNMENT, ExperimentConfig
from abkit.config.project_config import ProjectConfig
from abkit.planning.draft import (
    DraftComparison,
    DraftExperiment,
    plan_draft,
    plan_metric_candidates,
)
from abkit.planning.plan import (
    PlanLimits,
    PlanningError,
    PlanOptions,
    plan_experiment,
    resolve_arrival_rate,
    validate_plan_inputs,
)
from tests.e2e.test_first_run import SeedMirrorWarehouse

runner = CliRunner()
EXP = "example_signup_test"
CR = "example_signup_cr"
ARPU = "example_arpu"


@pytest.fixture
def scaffold(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    root = tmp_path / "demo"
    monkeypatch.chdir(root)
    warehouse = SeedMirrorWarehouse()
    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", lambda self: warehouse)
    import abkit.pipeline.driver as driver_mod

    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(2024, 8, 1))
    context = load_project_context()
    return context, warehouse


def _experiment(context) -> ExperimentConfig:
    [(_path, experiment)] = select_experiments(context.root, (EXP,))[0]
    return experiment


def _plan(context, warehouse, experiment=None, **options):
    return plan_experiment(
        experiment or _experiment(context),
        project=context.project,
        project_root=context.root,
        metrics_by_name=context.metrics_by_name,
        manager=warehouse,
        options=PlanOptions(**options),
    )


OVERRIDES = {
    CR: {"prop": 0.1, "n": 10000.0},
    ARPU: {"mean": 12.5, "std": 30.0, "n": 8000.0, "corr": 0.6},
}


def _example_draft(**changes) -> DraftExperiment:
    """The scaffolded example experiment, as a draft."""
    fields = {
        "name": EXP,
        "variants": ["control", "treatment"],
        "expected_split": {"control": 0.5, "treatment": 0.5},
        "timezone": "UTC",
        "start_ts": date(2024, 7, 1),
        "duration_days": 14,
        "cadence": "1d",
        "alpha": 0.05,
        "correction": "bonferroni",
        "comparisons": [
            DraftComparison(
                metric=CR,
                is_main_metric=True,
                method={
                    "name": "z-test",
                    "params": {"test_type": "relative", "calculate_mde": True},
                },
            ),
            DraftComparison(
                metric=ARPU,
                method={
                    "name": "cuped-t-test",
                    "params": {"test_type": "relative", "covariate_lookback": "14d"},
                },
            ),
        ],
        "traffic_per_day": 2000.0,
    }
    fields.update(changes)
    return DraftExperiment(**fields)


class TestPlanExperiment:
    def test_the_plan_is_json_safe_and_carries_every_comparison(self, scaffold):
        context, warehouse = scaffold
        plan = _plan(context, warehouse, mde=0.05, baselines=OVERRIDES, arrival_rate=2000.0)
        payload = json.loads(json.dumps(plan.to_dict(), allow_nan=False))
        assert payload["experiment"] == EXP
        assert [c["metric"] for c in payload["comparisons"]] == [CR, ARPU]
        cr = payload["comparisons"][0]
        assert cr["sizing"]["required_n"] > 0 and cr["powered"] in (True, False)
        assert cr["runtime"]["rate_control_per_day"] == 1000.0
        assert payload["alpha"]["correction"] == "bonferroni"
        assert payload["comparisons"][1]["baseline"]["corr_used"] == 0.6

    def test_an_unreachable_target_is_the_string_inf_not_a_json_error(self, scaffold):
        context, warehouse = scaffold
        plan = _plan(
            context,
            warehouse,
            metric=CR,
            mde=0.1,
            baselines={CR: {"prop": 0.92, "n": 10000.0}},
            arrival_rate=1000.0,
        )
        cr = plan.to_dict()["comparisons"][0]
        assert cr["sizing"]["required_n"] == "inf"
        assert cr["runtime"]["days_to_required_n"] == "inf"
        json.dumps(plan.to_dict(), allow_nan=False)

    def test_a_refusal_is_a_planning_error_with_its_option(self, scaffold):
        context, warehouse = scaffold
        with pytest.raises(PlanningError, match="not a comparison") as caught:
            _plan(context, warehouse, metric="nope")
        assert caught.value.param_hint is None
        with pytest.raises(PlanningError, match="'corr'") as caught:
            _plan(context, warehouse, baselines={CR: {"prop": 0.1, "n": 100.0, "corr": 0.5}})
        assert caught.value.param_hint == "--baseline"

    @pytest.mark.parametrize(
        ("kwargs", "hint"),
        [
            ({"alpha": 1.5}, "--alpha"),
            ({"power": 0.0}, "--power"),
            ({"mde": -1.0}, "--mde"),
            ({"arrival_rate": 0.0}, "--arrival-rate"),
            ({"baseline_specs": ("nonsense",)}, "--baseline"),
            ({"from_history": "36h"}, "--from-history"),
        ],
    )
    def test_input_validation_names_the_option(self, kwargs, hint):
        base = {
            "alpha": None,
            "power": None,
            "mde": None,
            "arrival_rate": None,
            "baseline_specs": (),
            "from_history": None,
        }
        with pytest.raises(PlanningError) as caught:
            validate_plan_inputs(**{**base, **kwargs})
        assert caught.value.param_hint == hint

    def test_a_history_window_over_the_limit_is_refused_not_shortened(self, scaffold):
        context, warehouse = scaffold
        with pytest.raises(PlanningError, match="refused, not shortened") as caught:
            plan_experiment(
                _experiment(context),
                project=context.project,
                project_root=context.root,
                metrics_by_name=context.metrics_by_name,
                manager=warehouse,
                options=PlanOptions(from_history="30d"),
                limits=PlanLimits(max_history_days=14),
            )
        assert caught.value.param_hint == "--from-history"
        # at the limit it plans
        _plan(context, warehouse, from_history="14d")


class TestNoClickInPlanning:
    def test_the_planning_package_imports_no_click(self):
        package = Path(abkit.planning.__file__).parent
        for path in package.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                assert not any(n == "click" or n.startswith("click.") for n in names), path


class TestDraft:
    def test_a_draft_equal_to_an_experiment_plans_identically(self, scaffold):
        """The APP-2 DoD: same fields + same overrides ⇒ the same plan, field for field."""
        context, warehouse = scaffold
        options = {"mde": 0.05, "baselines": OVERRIDES, "arrival_rate": 2000.0}
        existing = _plan(context, warehouse, **options).to_dict()
        drafted = plan_draft(
            _example_draft(),
            project=context.project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
            options=PlanOptions(**options),
        )
        assert drafted.plan.to_dict() == existing

    def test_the_draft_yaml_is_refused_until_the_assignment_is_written(self, scaffold, tmp_path):
        context, warehouse = scaffold
        drafted = plan_draft(
            _example_draft(),
            project=context.project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
        )
        assert UNFILLED_ASSIGNMENT in drafted.yaml
        path = tmp_path / "draft.yml"
        path.write_text(drafted.yaml, encoding="utf-8")
        with pytest.raises(ValueError, match="draft placeholder"):
            ExperimentConfig.from_yaml_file(path)
        filled = drafted.yaml.replace(
            UNFILLED_ASSIGNMENT, "SELECT user_id, variant, exposure_ts FROM a"
        )
        path.write_text(filled, encoding="utf-8")
        assert ExperimentConfig.from_yaml_file(path).name == EXP

    def test_a_history_draft_derives_traffic_and_never_renders_the_assignment(
        self, scaffold, monkeypatch
    ):
        context, warehouse = scaffold
        import abkit.loaders.exposure_source as exposure_source

        def forbidden(*_a, **_k):
            raise AssertionError("a draft rendered its assignment")

        monkeypatch.setattr(exposure_source, "render_assignment_sql", forbidden)
        monkeypatch.setattr(exposure_source, "validate_and_snapshot", forbidden)
        drafted = plan_draft(
            _example_draft(traffic_per_day=None, from_history=True),
            project=context.project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
            options=PlanOptions(mde=0.05),
        )
        payload = drafted.to_dict()
        runtime = payload["comparisons"][0]["runtime"]
        assert runtime["rate_source"].startswith("history: ")
        # traffic = the history units over the planned duration, split to control
        units = payload["comparisons"][0]["baseline"]["n"]
        assert runtime["rate_control_per_day"] == pytest.approx(units / 14 * 0.5, rel=1e-12)
        assert "over the 14 days before the start" in runtime["rate_source"]
        assert any("UPPER bound" in note for note in payload["draft"]["notes"])
        assert any("raw variance" in note for note in payload["draft"]["notes"])
        assert "history 14d" in payload["comparisons"][0]["baseline"]["source"]

    def test_a_draft_needs_traffic_or_history(self):
        with pytest.raises(ValueError, match="traffic_per_day or from_history"):
            _example_draft(traffic_per_day=None)

    def test_the_method_comes_from_method_defaults_when_the_draft_names_none(self, scaffold):
        context, warehouse = scaffold
        project = context.project.model_copy(
            update={
                "statistics": context.project.statistics.model_copy(
                    update={
                        "method_defaults": {
                            "fraction": {"name": "z-test", "params": {"test_type": "absolute"}}
                        }
                    }
                )
            }
        )
        drafted = plan_draft(
            _example_draft(comparisons=[DraftComparison(metric=CR, is_main_metric=True)]),
            project=project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
            options=PlanOptions(baselines=OVERRIDES),
        )
        [comparison] = drafted.plan.to_dict()["comparisons"]
        assert (comparison["method"], comparison["test_type"]) == ("z-test", "absolute")
        # …and the built-in default when the project sets none
        fallback = plan_draft(
            _example_draft(comparisons=[DraftComparison(metric=ARPU, is_main_metric=True)]),
            project=context.project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
            options=PlanOptions(baselines={ARPU: {"mean": 12.5, "std": 30.0, "n": 8000.0}}),
        )
        assert fallback.plan.to_dict()["comparisons"][0]["method"] == "t-test"

    def test_an_unknown_metric_is_refused(self, scaffold):
        context, warehouse = scaffold
        with pytest.raises(PlanningError, match="not in the project's metric library"):
            plan_draft(
                _example_draft(comparisons=[DraftComparison(metric="nope", is_main_metric=True)]),
                project=context.project,
                project_root=context.root,
                metrics_by_name=context.metrics_by_name,
                manager=warehouse,
            )

    def test_the_backstop_refuses_to_derive_a_rate_from_a_placeholder(self, scaffold):
        context, warehouse = scaffold
        from abkit.planning.draft import build_draft_config

        experiment = build_draft_config(
            _example_draft(), project=context.project, metrics=context.metrics_by_name
        )
        with pytest.raises(PlanningError, match="draft placeholder"):
            resolve_arrival_rate(experiment, None, None, warehouse, context.root, experiment.grid())


class TestMethodDefaults:
    @pytest.mark.parametrize(
        "spec", [{"name": "nope"}, {"name": "t-test", "params": {"bogus": 1}}, {"params": {}}]
    )
    def test_a_default_the_registry_cannot_build_is_refused_at_load(self, spec):
        with pytest.raises(ValueError, match="method_defaults.sample"):
            ProjectConfig.model_validate(
                {
                    "name": "x",
                    "default_profile": "d",
                    "statistics": {"method_defaults": {"sample": spec}},
                }
            )

    def test_the_built_in_defaults_cover_every_metric_type(self):
        from typing import get_args

        from abkit.config.metric_config import MetricType

        statistics = ProjectConfig(name="x", default_profile="d").statistics
        assert {statistics.method_for(t)["name"] for t in get_args(MetricType)} == {
            "t-test",
            "z-test",
            "ratio-delta",
        }

    def test_an_unknown_metric_type_key_is_refused(self):
        with pytest.raises(ValueError):
            ProjectConfig.model_validate(
                {
                    "name": "x",
                    "default_profile": "d",
                    "statistics": {"method_defaults": {"rate": {"name": "t-test"}}},
                }
            )


class TestCandidates:
    def test_candidates_rank_by_relative_mde_and_keep_the_unrankable(self, scaffold):
        context, warehouse = scaffold
        (context.root / "metrics" / "aov.yml").write_text(
            "name: aov\ntype: ratio\ncolumns: {variant: variant, numerator: n, denominator: d}\n"
            "query: SELECT 1\n",
            encoding="utf-8",
        )
        metrics = dict(context.metrics_by_name)
        from abkit.config.metric_config import MetricConfig

        metrics["aov"] = MetricConfig.from_yaml_file(context.root / "metrics" / "aov.yml")
        ranking = plan_metric_candidates(
            _example_draft(),
            [ARPU, "aov", CR, ARPU],
            project=context.project,
            project_root=context.root,
            metrics_by_name=metrics,
            manager=warehouse,
        )
        payload = ranking.to_dict()
        names = [c["metric"] for c in payload["candidates"]]
        assert sorted(names[:2]) == sorted([ARPU, CR]) and names[2] == "aov"  # deduped
        mdes = [c.achievable_mde for c in ranking.candidates if c.rankable]
        assert mdes == sorted(mdes)
        # the seed data has no conversions before the start: a zero baseline ranks
        # last with "inf" (JSON) and says why
        assert payload["candidates"][1]["achievable_mde"] == "inf"
        assert "baseline is zero" in payload["candidates"][1]["notes"][0]
        assert "ratio" in payload["candidates"][2]["reason"]
        assert any("guardrails are chosen for harm" in c for c in payload["caveats"])
        json.dumps(payload, allow_nan=False)

    def test_a_cuped_default_is_ranked_as_a_t_test_and_says_so(self, scaffold):
        context, warehouse = scaffold
        project = ProjectConfig.model_validate(
            {
                **context.project.model_dump(),
                "statistics": {
                    **context.project.statistics.model_dump(),
                    "method_defaults": {
                        "sample": {"name": "cuped-t-test", "params": {"covariate_lookback": "14d"}}
                    },
                },
            }
        )
        ranking = plan_metric_candidates(
            _example_draft(),
            [ARPU],
            project=project,
            project_root=context.root,
            metrics_by_name=context.metrics_by_name,
            manager=warehouse,
        )
        [candidate] = ranking.candidates
        assert candidate.rankable
        assert "ranked as a plain t-test" in candidate.notes[0]

    def test_too_many_candidates_are_refused_not_truncated(self, scaffold):
        context, warehouse = scaffold
        with pytest.raises(PlanningError, match="refused, not truncated"):
            plan_metric_candidates(
                _example_draft(),
                [ARPU, CR],
                project=context.project,
                project_root=context.root,
                metrics_by_name=context.metrics_by_name,
                manager=warehouse,
                limits=PlanLimits(max_candidates=1),
            )


class TestJsonFlag:
    def test_json_is_one_document_on_stdout(self, scaffold):
        result = runner.invoke(
            cli,
            [
                "plan",
                "--select",
                EXP,
                "--json",
                "--mde",
                "0.05",
                "--baseline",
                "example_signup_cr:prop=0.1,n=10000",
                "--arrival-rate",
                "2000",
            ],
        )
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["failed"] == []
        [plan] = payload["plans"]
        assert plan["experiment"] == EXP
        assert plan["comparisons"][0]["runtime"]["rate_control_per_day"] == 1000.0

    def test_json_matches_the_library(self, scaffold):
        context, warehouse = scaffold
        result = runner.invoke(
            cli,
            [
                "plan",
                "--select",
                EXP,
                "--json",
                "--baseline",
                "example_signup_cr:prop=0.1,n=10000",
                "--arrival-rate",
                "500",
            ],
        )
        library = _plan(
            context, warehouse, baselines={CR: {"prop": 0.1, "n": 10000.0}}, arrival_rate=500.0
        ).to_dict()
        assert json.loads(result.output)["plans"] == [library]

    def test_a_failed_experiment_is_listed_and_exits_non_zero(self, scaffold):
        context, _warehouse = scaffold
        (context.root / "experiments" / "three.yml").write_text(
            (context.root / "experiments" / f"{EXP}.yml")
            .read_text(encoding="utf-8")
            .replace(f"name: {EXP}", "name: three")
            .replace("variants: [control, treatment]", "variants: [control, b, c]")
            .replace(
                "expected_split: {control: 0.5, treatment: 0.5}",
                "expected_split: {control: 0.4, b: 0.3, c: 0.3}",
            ),
            encoding="utf-8",
        )
        result = runner.invoke(cli, ["plan", "--select", "three", "--json"])
        assert result.exit_code == 1
        payload = json.loads(result.output)
        assert payload["plans"] == [] and payload["failed"][0]["experiment"] == "three"

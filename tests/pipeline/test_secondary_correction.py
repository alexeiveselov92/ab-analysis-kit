"""``secondary_correction: none`` — correct only the main and the safety metrics.

The product ask: a team tracks many exploratory metrics, and under the default
two-tier scheme every one of them shrinks the level the SAFETY metrics are tested
at. The knob is m13 D8 for the third role, with the same two halves: an OTHER
metric (neither main nor guardrail) is tested at the RAW alpha, AND it leaves the
secondary divisor — so the corrected tier holds the guardrails alone.

Resolving only the first half helps the exploratory metrics and leaves every
guardrail exactly as weak as before, which is the opposite of the point.
"""

from __future__ import annotations

import pytest
from synthetic_ab import METRICS, PROJECT, SyntheticWarehouse

from abkit.config import ExperimentConfig, ProjectConfig
from abkit.database.internal_tables import InternalTablesManager
from abkit.pipeline import PipelineStep, run_experiment
from abkit.pipeline.analyze import comparison_alpha, effective_alphas
from abkit.pipeline.readout import _untiered_metrics
from abkit.pipeline.readout_snapshot import readout_config_id

METHOD = {"name": "t-test", "params": {"test_type": "relative"}}

#: 1 main + 2 others + 2 guardrails over 2 variants (one pair), so the divisors
#: read directly: inherit ⇒ 4 non-main share α/4; others out ⇒ the 2 guardrails
#: share α/2 and the others take α.
MIXED = [
    {"metric": "arpu", "is_main_metric": True, "method": METHOD},
    {"metric": "clicks", "method": METHOD},
    {"metric": "views", "method": METHOD},
    {"metric": "crashes", "is_guardrail": True, "method": METHOD},
    {"metric": "refunds", "is_guardrail": True, "method": METHOD},
]


def _experiment(comparisons: list[dict] = MIXED, **overrides) -> ExperimentConfig:
    payload: dict = {
        "name": "secondary_test",
        "start_ts": "2024-07-01",
        "horizon_ts": "2024-07-06",
        "unit_key": "user_id",
        "assignment": {
            "query": "SELECT user_id, variant, exposure_ts FROM assignments",
            "variants": ["control", "treatment"],
            "expected_split": {"control": 0.5, "treatment": 0.5},
        },
        "comparisons": comparisons,
    }
    payload.update(overrides)
    return ExperimentConfig.model_validate(payload)


def _project(**statistics) -> ProjectConfig:
    return ProjectConfig.model_validate(
        {"name": "p", "default_profile": "dev", "statistics": {"alpha": 0.05, **statistics}}
    )


def _levels(exp: ExperimentConfig, project: ProjectConfig) -> dict[str, float]:
    alphas = effective_alphas(exp, project)
    return {c.metric: comparison_alpha(c, alphas) for c in exp.comparisons}


class TestTiering:
    def test_inherit_moves_nothing(self) -> None:
        project = _project()
        assert project.statistics.secondary_correction == "inherit"
        alphas = effective_alphas(_experiment(), project)
        assert alphas.metrics_count == 4
        assert alphas.other is None
        assert _levels(_experiment(), project) == pytest.approx(
            {"arpu": 0.05, "clicks": 0.0125, "views": 0.0125, "crashes": 0.0125, "refunds": 0.0125}
        )

    def test_none_gives_the_others_the_raw_alpha_AND_the_guardrails_their_power(self) -> None:
        """Both halves: the others at α, and the guardrails divided by 2, not 4."""
        project = _project(secondary_correction="none")
        alphas = effective_alphas(_experiment(), project)
        assert alphas.metrics_count == 2  # the guardrails alone
        assert _levels(_experiment(), project) == pytest.approx(
            {"arpu": 0.05, "clicks": 0.05, "views": 0.05, "crashes": 0.025, "refunds": 0.025}
        )

    def test_both_knobs_none_leave_every_non_main_at_the_raw_alpha(self) -> None:
        project = _project(secondary_correction="none", guardrail_correction="none")
        alphas = effective_alphas(_experiment(), project)
        assert alphas.metrics_count == 0
        assert list(_levels(_experiment(), project).values()) == pytest.approx([0.05] * 5)

    def test_others_only_experiment_does_not_fall_back_to_the_main_alpha(self) -> None:
        """With no guardrail the secondary tier is empty (``secondary is None``);
        the others must still get α, never the main tier's α/pairs fallback."""
        exp = _experiment(
            [
                {"metric": "arpu", "is_main_metric": True, "method": METHOD},
                {"metric": "clicks", "method": METHOD},
            ],
            assignment={
                "query": "SELECT user_id, variant, exposure_ts FROM assignments",
                "variants": ["a", "b", "c"],
                "expected_split": {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3},
            },
        )
        levels = _levels(exp, _project(secondary_correction="none"))
        assert levels["arpu"] == pytest.approx(0.05 / 3)  # main: ÷ C(3,2)
        assert levels["clicks"] == pytest.approx(0.05)

    def test_experiment_override_beats_the_project(self) -> None:
        exp = _experiment(secondary_correction="inherit")
        assert _levels(exp, _project(secondary_correction="none"))["clicks"] == pytest.approx(
            0.0125
        )
        exp = _experiment(secondary_correction="none")
        assert _levels(exp, _project())["clicks"] == pytest.approx(0.05)

    def test_no_alpha_moves_when_the_correction_is_read_time(self) -> None:
        """Under Holm/BH every row carries the raw alpha anyway; the knob acts on
        the read-time FAMILY instead (next class)."""
        project = _project(correction="holm", secondary_correction="none")
        assert list(_levels(_experiment(), project).values()) == pytest.approx([0.05] * 5)


class TestReadTimeFamily:
    def test_the_others_leave_the_family(self) -> None:
        """At read time the family IS the divisor, so the same declaration must
        take the others out of it — else the knob is a no-op under Holm/BH."""
        exp = _experiment(secondary_correction="none")
        assert _untiered_metrics(exp, _project()) == {"clicks", "views"}

    def test_inherit_keeps_everyone_in(self) -> None:
        assert _untiered_metrics(_experiment(), _project()) == frozenset()

    def test_both_knobs_union(self) -> None:
        project = _project(secondary_correction="none", guardrail_correction="none")
        assert _untiered_metrics(_experiment(), project) == {
            "clicks",
            "views",
            "crashes",
            "refunds",
        }

    def test_the_project_default_reaches_the_family(self) -> None:
        assert _untiered_metrics(_experiment(), _project(secondary_correction="none")) == {
            "clicks",
            "views",
        }


class TestIdentityAndCatalog:
    def test_the_knob_moves_the_readout_identity(self) -> None:
        base = readout_config_id(_experiment(), _project())
        assert readout_config_id(_experiment(secondary_correction="none"), _project()) != base
        assert readout_config_id(_experiment(), _project(secondary_correction="none")) != base

    def test_the_catalog_writes_the_EFFECTIVE_value(self) -> None:
        """The driver must resolve it: the raw experiment field is NULL for every
        experiment that inherits, and NULL means "written before the knob"."""
        experiment = ExperimentConfig.model_validate(
            {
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
                    {"metric": "ctr", "method": {"name": "ratio-delta"}},
                ],
            }
        )
        for project_value, expected in (("inherit", "inherit"), ("none", "none")):
            project = PROJECT.model_copy(
                update={
                    "statistics": PROJECT.statistics.model_copy(
                        update={"secondary_correction": project_value}
                    )
                }
            )
            warehouse = SyntheticWarehouse()
            tables = InternalTablesManager(warehouse)
            outcome = run_experiment(
                experiment, METRICS, project, warehouse, tables, steps=[PipelineStep.READOUT]
            )
            assert outcome.status == "completed", outcome.error
            row = tables.get_experiment("catalog")
            assert row is not None
            assert row["secondary_correction"] == expected

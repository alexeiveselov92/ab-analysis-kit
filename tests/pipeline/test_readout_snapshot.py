"""m18 RO-1: the readout snapshot — ``evaluate()`` persisted per look.

The claim the milestone rests on (§0.4(4)): the persisted snapshot at every
look equals what the live readout says over the rows up to that look, so two
paths to one answer cannot drift. Everything here compares the tables against
an INDEPENDENT live call — ``load_results`` + the declared-pair split +
``evaluate`` — never against the snapshot module's own record builder, which
would compare the code with itself.

The rest pins RO-1(c)'s re-evaluation rule from the outside: what a run
rewrites is decided by persisted state, so each case below changes the state
in a way no run "remembers" and checks the next run notices.
"""

from __future__ import annotations

import ast
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from synthetic_ab import METRICS, PROJECT, START, SyntheticWarehouse

from abkit.config import ExperimentConfig, ProjectConfig
from abkit.database.internal_tables import InternalTablesManager
from abkit.notify.dispatch import load_experiment_readout
from abkit.pipeline import PipelineStep, readout_snapshot, run_experiment
from abkit.pipeline import readout as readout_module
from abkit.pipeline.driver import READOUT_SKIPPED_NOTE
from abkit.pipeline.readout import evaluate
from abkit.pipeline.readout_snapshot import readout_config_id

NOW = datetime(2024, 7, 20)
DAYS = 8
LIFTS = {"control": 1.0, "b": 1.25, "c": 1.0, "d": 0.85}

TTEST = {"name": "t-test", "params": {"test_type": "relative"}}
ZTEST = {"name": "z-test", "params": {"test_type": "relative"}}
DELTA = {"name": "ratio-delta", "params": {"test_type": "relative"}}


def _seed(warehouse: SyntheticWarehouse, arms: list[str], n_per_arm: int = 150) -> None:
    """Per-arm lifts, so verdicts and rollups are not all the same word."""
    for arm in arms:
        for i in range(n_per_arm):
            warehouse.cohort.append((f"{arm}{i:03d}", arm, START + timedelta(hours=1)))
    for unit, arm, _ in warehouse.cohort:
        idx = int(unit[len(arm) :])
        lift = LIFTS[arm]
        base = 1.0 + (idx % 7) * 0.5
        for day in range(DAYS):
            ts = START + timedelta(days=day, hours=12)
            wiggle = ((idx * 7 + day) % 5) * 0.3
            warehouse.events["user_revenue"].append(
                (unit, arm, ts, {"gross_usd": (base + wiggle) * lift})
            )
            trials = 2.0 + (idx + day) % 3
            converted = float((idx + day) % 2) * min(lift, 1.0)
            warehouse.events["user_conversions"].append(
                (unit, arm, ts, {"conversions": converted, "trials": trials})
            )
            views = 5.0 + (idx + day) % 4
            warehouse.events["user_engagement"].append(
                (unit, arm, ts, {"clicks": (1.0 + (idx * 3 + day) % 4) * lift, "views": views})
            )


def _experiment(arms: list[str], **overrides) -> ExperimentConfig:
    payload: dict = {
        "name": "snap",
        "start_ts": "2024-07-01",
        "horizon_ts": "2024-07-09",
        "unit_key": "user_id",
        "assignment": {
            "query": "SELECT user_id, variant, exposure_ts FROM assignments",
            "variants": arms,
            "expected_split": {arm: 1 / len(arms) for arm in arms},
        },
        "readout": {"stabilization_days": 2},
        "comparisons": [
            {"metric": "arpu", "is_main_metric": True, "method": TTEST, "min_effect": 0.05},
            {"metric": "conversion", "is_guardrail": True, "method": ZTEST},
            {"metric": "ctr", "method": DELTA},
        ],
    }
    payload.update(overrides)
    return ExperimentConfig.model_validate(payload)


def _store(arms: list[str], clickhouse_like: bool = False):
    warehouse = SyntheticWarehouse()
    warehouse._clickhouse_like = clickhouse_like
    _seed(warehouse, arms)
    return warehouse, InternalTablesManager(warehouse)


def _run(warehouse, tables, experiment, project=PROJECT, **kwargs):
    kwargs.setdefault("now_utc", NOW)
    outcome = run_experiment(experiment, METRICS, project, warehouse, tables, **kwargs)
    assert outcome.status == "completed", outcome.error
    return outcome


def _live_rows(experiment, tables) -> list[dict]:
    """The live doors' row set, rebuilt here rather than imported."""
    kept, _ = experiment.split_declared_rows(tables.load_results(experiment.name))
    return kept


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=0.0)


def assert_snapshot_matches_live(experiment, tables, project=PROJECT) -> int:
    """Field-for-field, every look, against ``evaluate(rows ≤ look)``.

    Returns the number of decisive main verdicts seen, so a caller can prove
    the fixture was not all-INCONCLUSIVE (a parity check over one word is a
    weak one).
    """
    rows = _live_rows(experiment, tables)
    looks = sorted({row["end_ts"] for row in rows if _declared(experiment, row)})
    readouts, rollups = tables.load_readout_snapshot(experiment.name)
    assert looks, "the fixture computed nothing"
    assert sorted({r["end_ts"] for r in rollups}) == looks
    assert sorted({r["end_ts"] for r in readouts}) == looks

    pairs = experiment.contrast_pairs()
    config_id = readout_config_id(experiment, project)
    decisive = 0
    for look in looks:
        live = evaluate(experiment, [r for r in rows if r["end_ts"] <= look], project=project)
        at_look = {
            (r["metric"], r["name_1"], r["name_2"]): r for r in readouts if r["end_ts"] == look
        }
        # the grain: every comparison × every declared pair, nothing else
        assert set(at_look) == {(c.metric, *pair) for c in experiment.comparisons for pair in pairs}
        for row in at_look.values():
            assert row["readout_config_id"] == config_id
        for verdict in live.verdicts:
            row = at_look[(verdict.metric, verdict.name_1, verdict.name_2)]
            assert row["comparison_role"] == "main"
            assert row["pair_role"] == verdict.role
            assert row["verdict"] == verdict.verdict
            assert row["verdict_end_ts"] == verdict.end_ts
            assert bool(row["judged"]) == verdict.judged
            assert bool(row["family_divergence"]) == verdict.family_divergence
            assert json.loads(row["rationale"]) == list(verdict.rationale)
            assert json.loads(row["caveats"]) == list(verdict.caveats)
            assert _close(row["pair_mde"], verdict.mde)
            assert _close(row["min_effect"], verdict.min_effect)
            if verdict.end_ts == look:
                # an independent check of the per-row significance: the
                # verdict's own `significant` is read off the same family at
                # its latest row, so the two must agree whenever that row IS
                # this look (NULL only when the row was not informative)
                assert row["significant"] in (verdict.significant, None)
                if row["significant"] is None:
                    assert not verdict.significant
            decisive += verdict.verdict != "INCONCLUSIVE"
            for status in verdict.guardrails:
                guard = at_look[(status.metric, verdict.name_1, verdict.name_2)]
                assert guard["comparison_role"] == "guardrail"
                assert bool(guard["guardrail_regressed"]) == status.regressed
        persisted_rollups = {r["metric"]: r for r in rollups if r["end_ts"] == look}
        assert set(persisted_rollups) == {r.metric for r in live.rollups}
        for rollup in live.rollups:
            row = persisted_rollups[rollup.metric]
            assert row["leader"] == rollup.leader
            assert row["separation"] == rollup.separation
            for field in ("indistinguishable", "losers", "guardrail_regressed"):
                assert json.loads(row[field]) == list(getattr(rollup, field)), field
            assert json.loads(row["rationale"]) == list(rollup.rationale)
            assert json.loads(row["caveats"]) == list(rollup.caveats)
            assert bool(row["srm_flag"]) == live.srm_flag
            assert _close(row["srm_pvalue"], live.srm_pvalue)
            assert row["leaders_agree"] == live.leaders_agree
            assert json.loads(row["warnings"]) == list(live.warnings)
    return decisive


def _declared(experiment, row) -> bool:
    configured = {c.metric: c.method.method_config_id for c in experiment.comparisons}
    return configured.get(row["metric"]) == row["method_config_id"] and (
        row["name_1"],
        row["name_2"],
    ) in set(experiment.contrast_pairs())


class TestPersistedEqualsLive:
    @pytest.mark.parametrize("arms", [["control", "b"], ["control", "b", "c", "d"]])
    @pytest.mark.parametrize("correction", ["bonferroni", "benjamini_hochberg"])
    def test_every_look_matches_evaluate(self, arms, correction):
        warehouse, tables = _store(arms)
        experiment = _experiment(arms, correction=correction)
        outcome = _run(warehouse, tables, experiment)
        assert outcome.readout is not None and outcome.readout.startswith("rewrote")
        decisive = assert_snapshot_matches_live(experiment, tables)
        assert decisive, "every verdict was INCONCLUSIVE — the parity check proved little"

    def test_the_latest_look_is_what_the_doors_say(self):
        """MCP `get_readout` and notifications call `load_experiment_readout`."""
        arms = ["control", "b", "c", "d"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms, correction="benjamini_hochberg")
        _run(warehouse, tables, experiment)
        door, _rows = load_experiment_readout(experiment, tables, project=PROJECT)
        readouts, rollups = tables.load_readout_snapshot(experiment.name)
        latest = max(r["end_ts"] for r in rollups)
        for verdict in door.verdicts:
            (row,) = [
                r
                for r in readouts
                if r["end_ts"] == latest
                and (r["metric"], r["name_1"], r["name_2"])
                == (verdict.metric, verdict.name_1, verdict.name_2)
            ]
            assert row["verdict"] == verdict.verdict
        for rollup in door.rollups:
            (row,) = [r for r in rollups if r["end_ts"] == latest and r["metric"] == rollup.metric]
            assert row["leader"] == rollup.leader
            assert json.loads(row["warnings"]) == list(door.warnings)

    def test_clickhouse_semantics_collapse_an_incremental_write(self):
        """Insert-only re-evaluation leaves two versions of a key until a merge;
        a FINAL read must see one, and see the newer."""
        arms = ["control", "b"]
        warehouse, tables = _store(arms, clickhouse_like=True)
        experiment = _experiment(arms)
        _run(warehouse, tables, experiment)
        last = max(r["end_ts"] for r in tables.load_results(experiment.name))
        tables.delete_results(experiment.name, metric="ctr", from_ts=last)
        refresh = _readout_only(warehouse, tables, experiment)
        assert refresh.startswith("re-evaluated")
        assert_snapshot_matches_live(experiment, tables)


def _readout_only(warehouse, tables, experiment, project=PROJECT) -> str:
    outcome = _run(warehouse, tables, experiment, project=project, steps=[PipelineStep.READOUT])
    assert outcome.readout is not None
    return outcome.readout


class TestWhatARunReEvaluates:
    def test_nothing_moved_writes_nothing(self):
        arms = ["control", "b"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms)
        _run(warehouse, tables, experiment)
        before = tables.load_readout_snapshot(experiment.name)
        outcome = _run(warehouse, tables, experiment)
        assert outcome.readout == "snapshot current — no look moved"
        assert tables.load_readout_snapshot(experiment.name) == before

    def test_a_knob_edit_with_nothing_pending_rewrites_everything(self):
        """The edit changes no `_ab_results` row and plans no cutoff — the
        identity alone has to carry it."""
        arms = ["control", "b"]
        warehouse, tables = _store(arms)
        _run(warehouse, tables, _experiment(arms))
        edited = _experiment(arms, readout={"stabilization_days": 5})
        outcome = _run(warehouse, tables, edited)
        assert outcome.cutoffs_planned == 0
        assert outcome.readout.startswith("rewrote")
        assert_snapshot_matches_live(edited, tables)

    def test_a_metric_run_re_evaluates_only_from_the_first_touched_look(self, monkeypatch):
        """`--metric` + `--full-refresh` rewrites one metric's tail; under BH the
        family at those looks is every metric's, so the readout re-scores all
        of them — and the earlier looks are KEPT, counted not timed."""
        arms = ["control", "b", "c"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms, correction="benjamini_hochberg")
        _run(warehouse, tables, experiment)
        looks = sorted({r["end_ts"] for r in tables.load_results(experiment.name)})
        first_touched = looks[-3]

        calls: list[datetime] = []
        real = readout_snapshot.evaluate

        def counting(experiment, rows, *, project=None):
            calls.append(max(row["end_ts"] for row in rows))
            return real(experiment, rows, project=project)

        monkeypatch.setattr(readout_snapshot, "evaluate", counting)
        outcome = _run(
            warehouse,
            tables,
            experiment,
            metric_filter="ctr",
            full_refresh_window=(first_touched, looks[-1] + timedelta(days=1)),
        )
        assert outcome.results_written > 0
        assert outcome.readout.startswith("re-evaluated")
        assert sorted(calls) == looks[-3:]
        monkeypatch.undo()
        assert_snapshot_matches_live(experiment, tables)

    def test_rows_written_by_a_run_without_the_step_are_picked_up_later(self):
        """The old `--steps` string writes rows and leaves the snapshot — the
        next run that includes the step must notice, though IT wrote nothing."""
        arms = ["control", "b"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms)
        old_steps = [s for s in PipelineStep if s is not PipelineStep.READOUT]
        _run(warehouse, tables, experiment, now_utc=datetime(2024, 7, 5))
        outcome = _run(warehouse, tables, experiment, steps=old_steps)
        assert outcome.results_written > 0
        assert READOUT_SKIPPED_NOTE in outcome.warnings
        assert outcome.readout is None
        assert _readout_only(warehouse, tables, experiment).startswith("re-evaluated")
        assert_snapshot_matches_live(experiment, tables)

    def test_a_pruned_orphaned_series_moves_the_looks_after_it(self):
        """`abk clean` deletes rows and writes none back: only a digest over
        PERSISTED state can see that the orphaned-series warning is gone."""
        arms = ["control", "b"]
        warehouse, tables = _store(arms)
        _run(warehouse, tables, _experiment(arms))
        retuned = _experiment(
            arms,
            comparisons=[
                {"metric": "arpu", "is_main_metric": True, "method": TTEST, "min_effect": 0.05},
                {"metric": "conversion", "is_guardrail": True, "method": ZTEST},
                {"metric": "ctr", "method": {**DELTA, "params": {"test_type": "absolute"}}},
            ],
        )
        _run(warehouse, tables, retuned)
        _, rollups = tables.load_readout_snapshot(retuned.name)
        assert any("orphaned" in w for r in rollups for w in json.loads(r["warnings"]))

        stale_id = _experiment(arms).comparisons[2].method.method_config_id
        tables.delete_results(retuned.name, metric="ctr", method_config_id=stale_id)
        assert _readout_only(warehouse, tables, retuned).startswith("re-evaluated")
        _, rollups = tables.load_readout_snapshot(retuned.name)
        assert not any("orphaned" in w for r in rollups for w in json.loads(r["warnings"]))
        assert_snapshot_matches_live(retuned, tables)

    def test_a_row_between_looks_still_moves_the_later_looks(self):
        """Why the digest is CUMULATIVE. An orphaned series whose cutoff is not
        a snapshot look (another cadence, another lattice) still feeds the
        orphaned-series warning at every later look — so inserting it, and
        `abk clean` pruning it, must both move those looks. A digest over each
        look's own rows sees neither."""
        arms = ["control", "b"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms)
        _run(warehouse, tables, experiment)
        looks = sorted({r["end_ts"] for r in tables.load_results(experiment.name)})
        (template,) = [
            r for r in tables.load_results(experiment.name, metric="ctr") if r["end_ts"] == looks[2]
        ]
        orphan_id = "0" * 64
        orphan = {k: v for k, v in template.items() if k != "created_at"}
        orphan.update(method_config_id=orphan_id, end_ts=looks[2] - timedelta(hours=6))
        tables.save_results({k: np.array([v], dtype=object) for k, v in orphan.items()})

        assert _readout_only(warehouse, tables, experiment).startswith("re-evaluated")
        _, rollups = tables.load_readout_snapshot(experiment.name)
        warned = {
            r["end_ts"] for r in rollups if any("orphaned" in w for w in json.loads(r["warnings"]))
        }
        assert warned == set(looks[2:])

        tables.delete_results(experiment.name, metric="ctr", method_config_id=orphan_id)
        assert _readout_only(warehouse, tables, experiment).startswith("re-evaluated")
        assert_snapshot_matches_live(experiment, tables)

    def test_a_vanished_look_leaves_the_snapshot(self):
        arms = ["control", "b"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms)
        _run(warehouse, tables, experiment)
        last = max(r["end_ts"] for r in tables.load_results(experiment.name))
        tables.delete_results(experiment.name, from_ts=last)
        assert "1 vanished look(s) removed" in _readout_only(warehouse, tables, experiment)
        _, rollups = tables.load_readout_snapshot(experiment.name)
        assert last not in {r["end_ts"] for r in rollups}
        assert_snapshot_matches_live(experiment, tables)

    def test_narrowing_the_family_removes_the_stale_pairs(self):
        arms = ["control", "b", "c"]
        warehouse, tables = _store(arms)
        _run(warehouse, tables, _experiment(arms))
        narrowed = _experiment(arms, contrasts="vs_control")
        assert _readout_only(warehouse, tables, narrowed).startswith("rewrote")
        readouts, _ = tables.load_readout_snapshot(narrowed.name)
        assert {(r["name_1"], r["name_2"]) for r in readouts} == set(narrowed.contrast_pairs())
        assert_snapshot_matches_live(narrowed, tables)


class TestTheStep:
    def test_readout_alone_touches_no_cohort(self):
        """A concluded experiment whose assignment source is gone still backfills."""
        arms = ["control", "b"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms)
        _run(warehouse, tables, experiment, steps=[s for s in PipelineStep if s.value != "readout"])
        assert tables.load_readout_snapshot(experiment.name) == ([], [])
        warehouse.cohort.clear()
        warehouse.queries.clear()
        assert _readout_only(warehouse, tables, experiment).startswith("rewrote")
        assert not any("assignments" in query for query, _ in warehouse.queries)
        assert_snapshot_matches_live(experiment, tables)

    def test_a_failed_write_fails_the_run_and_keeps_the_results(self, monkeypatch):
        arms = ["control", "b"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms)

        def boom(*_args, **_kwargs):
            raise RuntimeError("warehouse refused the snapshot")

        monkeypatch.setattr(tables, "save_readout_snapshot", boom)
        outcome = run_experiment(experiment, METRICS, PROJECT, warehouse, tables, now_utc=NOW)
        assert outcome.status == "failed"
        assert "refused the snapshot" in (outcome.error or "")
        assert tables.load_results(experiment.name)
        monkeypatch.undo()
        assert _readout_only(warehouse, tables, experiment).startswith("rewrote")
        assert_snapshot_matches_live(experiment, tables)

    def test_the_step_is_in_the_default_and_parses(self):
        assert list(PipelineStep)[-1] is PipelineStep.READOUT
        assert PipelineStep.parse("readout") == [PipelineStep.READOUT]


class TestTheIdentity:
    """`readout_config_id` must move with every config input `evaluate()` reads."""

    ARMS = ["control", "b", "c"]

    def _id(self, project: ProjectConfig = PROJECT, **overrides) -> str:
        return readout_config_id(_experiment(self.ARMS, **overrides), project)

    @pytest.mark.parametrize(
        "overrides",
        [
            {"readout": {"stabilization_days": 3}},
            {"readout": {"stabilization_days": 2, "guardrail_policy": "warn"}},
            {"correction": "holm"},
            {"guardrail_correction": "none"},
            {"contrasts": "vs_control"},
            {"sequential": {"enabled": True}},
            {"timezone": "Europe/Moscow"},
            {"horizon_ts": "2024-07-10"},
            {"cadence": "12h", "data_lag": "1h"},
            {
                "assignment": {
                    "query": "SELECT user_id, variant, exposure_ts FROM assignments",
                    "variants": ["control", "c", "b"],
                    "expected_split": {"control": 1 / 3, "b": 1 / 3, "c": 1 / 3},
                }
            },
            {
                "assignment": {
                    "query": "SELECT user_id, variant, exposure_ts FROM assignments",
                    "variants": ["control", "b", "c"],
                    "expected_split": {"control": 1 / 3, "b": 1 / 3, "c": 1 / 3},
                    "control": "b",
                }
            },
            {
                "comparisons": [
                    {"metric": "arpu", "is_main_metric": True, "method": TTEST, "min_effect": 0.1},
                    {"metric": "conversion", "is_guardrail": True, "method": ZTEST},
                    {"metric": "ctr", "method": DELTA},
                ]
            },
            {
                "comparisons": [
                    {
                        "metric": "arpu",
                        "is_main_metric": True,
                        "method": TTEST,
                        "min_effect": 0.05,
                        "desired_direction": "decrease",
                    },
                    {"metric": "conversion", "is_guardrail": True, "method": ZTEST},
                    {"metric": "ctr", "method": DELTA},
                ]
            },
            {
                "comparisons": [
                    {"metric": "arpu", "is_main_metric": True, "method": TTEST, "min_effect": 0.05},
                    {"metric": "ctr", "method": DELTA},
                    {"metric": "conversion", "is_guardrail": True, "method": ZTEST},
                ]
            },
        ],
        ids=lambda overrides: ",".join(sorted(overrides)),
    )
    def test_each_input_moves_it(self, overrides):
        assert self._id(**overrides) != self._id()

    def test_the_project_default_correction_moves_it(self):
        bh = ProjectConfig.model_validate(
            {"name": "p", "default_profile": "dev", "statistics": {"correction": "holm"}}
        )
        assert self._id(project=bh) != self._id()

    def test_a_decision_code_change_moves_it(self, monkeypatch):
        before = self._id()
        monkeypatch.setattr(readout_snapshot, "READOUT_VERSION", readout_module.READOUT_VERSION + 1)
        assert self._id() != before

    def test_inputs_evaluate_does_not_read_leave_it_alone(self):
        assert self._id(description="anything") == self._id()


# ── the roster gate: every config attribute readout.py reaches is hashed ─────

#: config attributes ``readout.py`` reads and where ``readout_config_id`` covers
#: them. A NEW attribute fails the gate until it is classified here — and a
#: classification is a claim the identity test above should then exercise.
COVERED = {
    "experiment.comparisons": "comparisons",
    "experiment.contrast_pairs": "contrast_pairs",
    "experiment.control": "control",
    "experiment.treatments": "variants + control",
    "experiment.correction": "correction",
    "experiment.guardrail_correction": "guardrail_correction",
    "experiment.horizon_seconds": "start_ts + horizon_ts + timezone",
    "experiment.is_sub_day": "cadence",
    "experiment.readout": "stabilization_days + guardrail_policy",
    "experiment.sequential": "sequential_enabled",
    "experiment.split_declared_rows": "contrast_pairs",
    "experiment.name": "the experiment key itself",
    "comparison.metric": "comparisons",
    "comparison.desired_direction": "comparisons",
    "comparison.min_effect": "comparisons",
    "comparison.is_main_metric": "comparisons",
    "comparison.is_guardrail": "comparisons",
    "comparison.method": "comparisons (method_config_id)",
    "guardrail.metric": "comparisons",
    "guardrail.desired_direction": "comparisons",
    "project.statistics": "correction + guardrail_correction",
}
_CONFIG_NAMES = {"experiment", "comparison", "guardrail", "project", "c"}
_ALIASES = {"c": "comparison"}


def config_reads(source: str) -> set[str]:
    """``name.attr`` for every attribute read off a config-holding name."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in _CONFIG_NAMES
        ):
            found.add(f"{_ALIASES.get(node.value.id, node.value.id)}.{node.attr}")
    return found


READOUT_SOURCE = Path(readout_module.__file__).read_text(encoding="utf-8")


def test_every_config_read_in_the_readout_is_hashed():
    unclassified = config_reads(READOUT_SOURCE) - set(COVERED)
    # `c.name`/`c.default` are ParamSpec reads inside pair_mde (code, covered
    # by READOUT_VERSION), not config
    unclassified -= {"comparison.name", "comparison.default"}
    assert not unclassified, (
        f"readout.py reads {sorted(unclassified)}: add each to readout_config_id "
        "(or explain here why it cannot move a readout) and to COVERED"
    )


def test_the_roster_gate_bites():
    hostile = READOUT_SOURCE + "\n\ndef _x(experiment):\n    return experiment.new_knob\n"
    assert "experiment.new_knob" in config_reads(hostile) - set(COVERED)

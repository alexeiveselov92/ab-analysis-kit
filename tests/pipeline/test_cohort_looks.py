"""m18 RO-2: ``_ab_cohort_looks`` — per-arm units and the SRM, as of each look.

Every expectation here is computed INDEPENDENTLY of the module under test:
counts straight off the scripted cohort, the chi-square straight off scipy.
The sub-day case is checked against the gate's own per-look stamp on
``_ab_results`` instead, because in direct mode the gate and the table read
the same live counts through the same e-process — two code paths, one answer.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
import scipy.stats as sps
from synthetic_ab import METRICS, PROJECT, START, SyntheticWarehouse, seed_all_events

from abkit.config import ExperimentConfig
from abkit.database.internal_tables import InternalTablesManager
from abkit.pipeline import PipelineStep, run_experiment
from abkit.pipeline.cohort_looks import cohort_look_records

NOW = datetime(2024, 7, 20)
TTEST = {"name": "t-test", "params": {"test_type": "relative"}}
PREFIX = {"control": "c", "treatment": "t", "x": "x"}


def _cohort(arms: list[str]) -> list[tuple[str, str, datetime]]:
    """Nobody on day 0; balanced arrivals days 1–4; treatment floods days 5–7.

    So the first look has nothing to test, the early looks are healthy and the
    late ones are not — and the run-time gate (whole cohort) is red throughout.
    """
    cohort = []
    serial = 0
    for day in range(1, 8):
        for arm in arms:
            n = 120 if (arm == "treatment" and day >= 5) else 40
            for _ in range(n):
                ts = START + timedelta(days=day, hours=3)
                cohort.append((f"{PREFIX[arm]}{serial:04d}", arm, ts))
                serial += 1
            # exactly ON a daily look's edge: counted by the NEXT look only
            # (the exclusive ``exposure_ts < end_ts`` the metric windows use)
            for _ in range(3):
                cohort.append((f"{PREFIX[arm]}{serial:04d}", arm, START + timedelta(days=day)))
                serial += 1
    return cohort


def _store(arms: list[str]):
    warehouse = SyntheticWarehouse()
    warehouse.cohort.extend(_cohort(arms))
    seed_all_events(warehouse, days=8)
    return warehouse, InternalTablesManager(warehouse)


def _experiment(arms: list[str], copy: dict | None = None, **overrides) -> ExperimentConfig:
    assignment: dict = {
        "query": "SELECT user_id, variant, exposure_ts FROM assignments",
        "variants": arms,
        "expected_split": {arm: 1 / len(arms) for arm in arms},
    }
    if copy is not None:
        assignment["query"] += " WHERE 1 = 1 {{ ab_added_filters }}"
        assignment["cohort_copy"] = copy
    payload: dict = {
        "name": "looks",
        "start_ts": "2024-07-01",
        "horizon_ts": "2024-07-09",
        "unit_key": "user_id",
        "assignment": assignment,
        "comparisons": [{"metric": "arpu", "is_main_metric": True, "method": TTEST}],
    }
    payload.update(overrides)
    return ExperimentConfig.model_validate(payload)


def _run(warehouse, tables, experiment, **kwargs):
    kwargs.setdefault("now_utc", NOW)
    outcome = run_experiment(experiment, METRICS, PROJECT, warehouse, tables, **kwargs)
    assert outcome.status == "completed", outcome.error
    return outcome


def _by_look(tables, name="looks") -> dict[datetime, dict[str, dict]]:
    out: dict[datetime, dict[str, dict]] = {}
    for row in tables.load_cohort_looks(name):
        out.setdefault(row["end_ts"], {})[row["variant"]] = row
    return out


def _units(cohort, arm: str, look: datetime) -> int:
    return sum(1 for _, a, ts in cohort if a == arm and ts < look)


class TestEachLookDescribesItsOwnCohort:
    def test_daily_counts_and_the_chi_square_at_every_look(self):
        arms = ["control", "treatment"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms)
        outcome = _run(warehouse, tables, experiment)

        looks = [c.end_ts for c in experiment.grid().cutoffs]
        stored = _by_look(tables)
        assert sorted(stored) == looks and outcome.cohort_looks == len(looks)
        flags = []
        for look in looks:
            counts = [_units(warehouse.cohort, arm, look) for arm in arms]
            rows = [stored[look][arm] for arm in arms]
            assert [row["units"] for row in rows] == counts
            assert {row["srm_kind"] for row in rows} == {"chi2"}
            assert all(row["e_value"] is None for row in rows)
            assert [row["expected_share"] for row in rows] == [0.5, 0.5]
            if sum(counts) == 0:
                # nothing exposed yet: no test, and no fabricated "pass"
                assert all(row["srm_pvalue"] is None and not row["srm_flag"] for row in rows)
                flags.append(None)
                continue
            expected = sps.chisquare(counts, [sum(counts) / 2] * 2).pvalue
            assert [row["srm_pvalue"] for row in rows] == [pytest.approx(expected, rel=1e-12)] * 2
            flags.append(bool(rows[0]["srm_flag"]))
            assert rows[1]["srm_flag"] == rows[0]["srm_flag"]
        # the fixture's shape, so the assertions above saw both outcomes
        assert flags[0] is None and False in flags and flags[-1] is True

        # m18 D4: the gate's stamp tests the cohort through RUN time, so it is
        # red on every row — including looks this table calls healthy. That
        # divergence is the documented contract, not a defect.
        healthy = {look for look, flag in zip(looks, flags, strict=True) if flag is False}
        stamps = {row["end_ts"]: row["srm_flag"] for row in tables.load_results("looks")}
        assert healthy and all(stamps[look] for look in healthy)

    def test_sub_day_matches_the_gates_own_per_look_stamp(self):
        arms = ["control", "treatment"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms, cadence="12h", data_lag="1h")
        _run(warehouse, tables, experiment)

        stored = _by_look(tables)
        results = {row["end_ts"]: row for row in tables.load_results("looks")}
        assert len(stored) == len(experiment.grid().cutoffs) > 8
        assert any(row["srm_flag"] for row in results.values())
        for look, per_arm in stored.items():
            assert [per_arm[a]["units"] for a in arms] == [
                _units(warehouse.cohort, a, look) for a in arms
            ]
            for row in per_arm.values():
                assert row["srm_kind"] == "sequential_multinomial"
                assert row["e_value"] is not None
                assert row["srm_pvalue"] == pytest.approx(results[look]["srm_pvalue"], rel=1e-12)
                assert bool(row["srm_flag"]) == bool(results[look]["srm_flag"])

    def test_copy_mode_counts_the_live_source_not_the_copy(self):
        # the copy trails live by maturity_delay: at this clock it has not
        # absorbed the last days' arrivals, which the live cohort has
        now = datetime(2024, 7, 8, 12)
        arms = ["control", "treatment"]
        direct_wh, direct = _store(arms)
        _run(direct_wh, direct, _experiment(arms), now_utc=now)
        copy_wh, copied = _store(arms)
        copy_exp = _experiment(arms, copy={"enabled": True, "maturity_delay": "1d"})
        _run(copy_wh, copied, copy_exp, now_utc=now)

        def strip(rows):
            return [{k: v for k, v in r.items() if k != "computed_at"} for r in rows]

        assert strip(copied.load_cohort_looks("looks")) == strip(direct.load_cohort_looks("looks"))
        # not vacuous: the copy really does say something else at some look
        looks = sorted(_by_look(copied))
        from_copy = copied.get_exposure_count_stream("looks", looks, arms)
        stored = _by_look(copied)
        assert any(
            from_copy[i][a] != stored[look][a]["units"]
            for i, look in enumerate(looks)
            for a in arms
        )


def test_a_saturated_e_process_is_stored_as_null_not_inf():
    # 20000 vs 10000 sends the running log Bayes factor past ~709, where the
    # e-value is inf — which MySQL refuses, failing every later run
    experiment = _experiment(["control", "treatment"], cadence="12h", data_lag="1h")
    look = datetime(2024, 7, 2)
    (control, treatment) = cohort_look_records(
        experiment, [look], [{"control": 20000, "treatment": 10000}]
    )
    for row in (control, treatment):
        assert row["e_value"] is None and row["srm_flag"] is True
        assert row["srm_pvalue"] == 0.0


class TestTheSnapshotFollowsTheGrid:
    def test_a_look_that_left_the_grid_is_deleted_in_one_statement(self, monkeypatch):
        arms = ["control", "treatment"]
        warehouse, tables = _store(arms)
        _run(warehouse, tables, _experiment(arms))
        shorter = _experiment(arms, horizon_ts="2024-07-06")
        deletes: list[str] = []
        real = warehouse.delete_rows

        def spy(table, *args, **kwargs):
            if "_ab_cohort_looks" in table:
                deletes.append(table)
            return real(table, *args, **kwargs)

        monkeypatch.setattr(warehouse, "delete_rows", spy)
        _run(warehouse, tables, shorter)
        assert sorted(_by_look(tables)) == [c.end_ts for c in shorter.grid().cutoffs]
        # three looks left; one statement, not one ClickHouse mutation each
        assert len(deletes) == 1

    def test_only_complete_looks_are_written_and_a_raised_lag_deletes_nothing(self):
        arms = ["control", "treatment"]
        warehouse, tables = _store(arms)
        now = datetime(2024, 7, 5, 12)
        experiment = _experiment(arms)
        _run(warehouse, tables, experiment, now_utc=now)
        complete = [c.end_ts for c in experiment.grid().cutoffs if c.end_ts <= now]
        assert sorted(_by_look(tables)) == complete
        assert len(complete) < len(experiment.grid().cutoffs)
        # a look still in the grid but no longer complete did not LEAVE it
        _run(warehouse, tables, _experiment(arms, data_lag="3d"), now_utc=now)
        assert sorted(_by_look(tables)) == complete

    def test_a_failed_write_keeps_the_results_and_the_readout(self, monkeypatch):
        arms = ["control", "treatment"]
        warehouse, tables = _store(arms)

        def crash(*_args, **_kwargs):
            raise RuntimeError("connection lost")

        monkeypatch.setattr(tables, "save_cohort_looks", crash)
        failed = run_experiment(_experiment(arms), METRICS, PROJECT, warehouse, tables, now_utc=NOW)
        assert failed.status == "failed" and "connection lost" in failed.error
        assert tables.load_results("looks")
        assert all(tables.load_readout_snapshot("looks"))

    def test_an_arm_that_left_is_deleted(self):
        warehouse, tables = _store(["control", "treatment", "x"])
        _run(warehouse, tables, _experiment(["control", "treatment", "x"]))
        # the arm is retired at the source too, or the cohort validation refuses it
        warehouse.cohort[:] = [entry for entry in warehouse.cohort if entry[1] != "x"]
        _run(warehouse, tables, _experiment(["control", "treatment"]))
        stored = _by_look(tables)
        assert stored and all(
            set(per_arm) == {"control", "treatment"} for per_arm in stored.values()
        )
        assert {row["expected_share"] for row in tables.load_cohort_looks("looks")} == {0.5}

    def test_a_delete_that_died_is_finished_next_run(self, monkeypatch):
        arms = ["control", "treatment"]
        warehouse, tables = _store(arms)
        _run(warehouse, tables, _experiment(arms))
        shorter = _experiment(arms, horizon_ts="2024-07-06")

        def crash(*_args, **_kwargs):
            raise RuntimeError("connection lost")

        monkeypatch.setattr(tables, "delete_cohort_looks_before", crash)
        failed = run_experiment(shorter, METRICS, PROJECT, warehouse, tables, now_utc=NOW)
        assert failed.status == "failed"
        monkeypatch.undo()
        _run(warehouse, tables, shorter)
        assert sorted(_by_look(tables)) == [c.end_ts for c in shorter.grid().cutoffs]

    def test_a_readout_only_run_does_not_touch_it(self):
        arms = ["control", "treatment"]
        warehouse, tables = _store(arms)
        experiment = _experiment(arms)
        _run(warehouse, tables, experiment)
        before = tables.load_cohort_looks("looks")
        outcome = _run(warehouse, tables, experiment, steps=[PipelineStep.READOUT])
        assert outcome.cohort_looks is None
        assert tables.load_cohort_looks("looks") == before

"""M18 RO-4 — the exit gate (m18-implementation-plan.md §RO-4).

M18 writes ``evaluate()`` down: ``_ab_readouts``/``_ab_rollups`` per look,
``_ab_cohort_looks``, and the readout's inputs in ``_ab_experiments``. Its
posture (§0.3) is that nothing already persisted moves and that the written
answer is the live answer. Each leg below measures one half of that against an
oracle the snapshot code does not share:

1. **Persisted == live at every look**, over the configuration matrix the claim
   is about — two and four arms, ``bonferroni`` / ``benjamini_hochberg`` /
   ``holm``, daily and sub-day, the direct and the copy cohort. The oracle is
   ``readout_parity`` (an independent ``evaluate()`` over a row set rebuilt from
   ``load_results``), and each fixture must produce decisive verdicts.
2. **Every door agrees at the latest look** — the readout door
   (``load_experiment_readout``, which MCP ``get_readout`` calls), the snapshot,
   the dashboard row, the notification contexts and the report — on a fixture
   whose readout carries a WARNING, because the row set is what RO-1(e) changed
   and warnings are where two row sets would disagree first.
3. **Reproduction against the release**: ``_m18_baseline`` ran unchanged in a
   ``v0.10.2`` worktree; at HEAD every captured field reproduces except the
   ENUMERATED catalog additions, each with its declared value per capture.
4. **Staleness**: seven ways a snapshot can fall behind its inputs, each
   followed by the normal run, must leave exactly the snapshot a fresh whole
   rewrite produces — and the catalog's ``readout_config_id`` must name it.
5. The ClickHouse leg (real ``FINAL``, real mutation) lives with the other
   real-server legs in ``test_first_run_clickhouse.py``.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from _m14_baseline import (
    COMPARISONS,
    FOUR_ARMS,
    LIFTS,
    NOW,
    START,
    TWO_ARMS,
    _recording_channel_class,
    build_context,
    experiment_payload,
    jsonable,
)
from _m18_baseline import DECLARED_MIN_EFFECT, capture_surface, declared_overrides
from readout_parity import assert_snapshot_matches_live, live_rows
from synthetic_ab import METRICS, PROJECT

from abkit.config import ExperimentConfig
from abkit.config.profile import NotificationChannelConfig
from abkit.control import reads
from abkit.control.serialize import to_jsonable
from abkit.notify.dispatch import (
    dispatch_experiment_signals,
    load_experiment_readout,
    readout_data_from_verdict,
)
from abkit.notify.factory import ChannelFactory
from abkit.pipeline import PipelineStep, readout_snapshot, run_experiment
from abkit.pipeline.readout import evaluate
from abkit.pipeline.readout_snapshot import readout_config_id
from abkit.reporting import build_report_payload
from abkit.tuning.overview import build_experiment_row

GOLDEN_PATH = Path(__file__).parent / "fixtures" / "readout_golden_0_10_2.json"
REL = 1e-9

SUB_DAY = {"cadence": "12h", "data_lag": "1h"}


def _copy_assignment(arms: tuple[str, ...]) -> dict[str, Any]:
    return {
        "query": "SELECT user_id, variant, exposure_ts FROM assignments "
        "WHERE 1 = 1 {{ ab_added_filters }}",
        "variants": list(arms),
        "expected_split": {arm: 1 / len(arms) for arm in arms},
        "cohort_copy": {"enabled": True, "maturity_delay": "1d"},
    }


def _experiment(arms: tuple[str, ...], **overrides: Any) -> ExperimentConfig:
    return ExperimentConfig.model_validate(experiment_payload(arms, **overrides))


def _run(warehouse, tables, experiment, **kwargs):
    kwargs.setdefault("now_utc", NOW)
    outcome = run_experiment(experiment, METRICS, PROJECT, warehouse, tables, **kwargs)
    assert outcome.status == "completed", outcome.error
    return outcome


def _fixture(arms: tuple[str, ...], **overrides: Any):
    warehouse, tables = build_context(arms)
    experiment = _experiment(arms, **overrides)
    _run(warehouse, tables, experiment)
    return warehouse, tables, experiment


def _snapshot(tables, name: str) -> tuple[list[dict], list[dict]]:
    """Both tables without the write stamp — the one column two equivalent
    writes legitimately differ in."""
    readouts, rollups = tables.load_readout_snapshot(name)

    def strip(rows: list[dict]) -> list[dict]:
        return [{k: v for k, v in r.items() if k != "computed_at"} for r in rows]

    return strip(readouts), strip(rollups)


def _assert_catalog_names_the_snapshot(tables, experiment) -> None:
    """RO-3: the catalog's identity equals every snapshot row's — the join BI
    uses to tell whether the persisted verdicts follow the catalog's rules."""
    expected = readout_config_id(experiment, PROJECT)
    catalog = tables.get_experiment(experiment.name)
    assert catalog is not None and catalog["readout_config_id"] == expected
    readouts, rollups = tables.load_readout_snapshot(experiment.name)
    assert {r["readout_config_id"] for r in readouts} == {expected}
    assert {r["readout_config_id"] for r in rollups} == {expected}


# ──────────────────────────────────────────── leg 1: persisted == live, every look

MATRIX = {
    "two_arm_daily_direct_bonferroni": (TWO_ARMS, {}),
    "four_arm_daily_direct_bh": (FOUR_ARMS, {"correction": "benjamini_hochberg"}),
    "two_arm_subday_copy_holm_declared": (TWO_ARMS, "declared"),
    "four_arm_subday_copy_bh": (
        FOUR_ARMS,
        {
            "correction": "benjamini_hochberg",
            **SUB_DAY,
            "assignment": _copy_assignment(FOUR_ARMS),
        },
    ),
}


@pytest.mark.parametrize("case", sorted(MATRIX))
def test_every_look_persists_what_evaluate_says(case):
    arms, overrides = MATRIX[case]
    if overrides == "declared":
        overrides = declared_overrides()
    _, tables, experiment = _fixture(arms, **overrides)

    decisive = assert_snapshot_matches_live(experiment, tables, project=PROJECT)
    assert decisive, f"{case}: every verdict INCONCLUSIVE — the parity proved little"
    _assert_catalog_names_the_snapshot(tables, experiment)

    # RO-2 describes the same looks the readout judged, one row per declared arm
    _, rollups = tables.load_readout_snapshot(experiment.name)
    cohort = tables.load_cohort_looks(experiment.name)
    assert {r["end_ts"] for r in cohort} == {r["end_ts"] for r in rollups}
    assert {r["variant"] for r in cohort} == set(arms)


def _late_arrivals(warehouse, arm: str, units: int, from_day: int) -> None:
    """Extra units of one arm enrolled mid-experiment, with the m14 seeding's
    event shape — so the cohort is balanced at the early looks and not after."""
    for index in range(units):
        unit = f"9{index:04d}"
        enrolled = START + timedelta(days=from_day, hours=1)
        warehouse.cohort.append((unit, arm, enrolled))
        for day in range(from_day, 14):
            ts = START + timedelta(days=day, hours=12)
            base = 1.0 + (index % 7) * 0.5
            warehouse.events["user_revenue"].append(
                (unit, arm, ts, {"gross_usd": base * LIFTS["user_revenue"][arm]})
            )
            warehouse.events["user_conversions"].append(
                (unit, arm, ts, {"conversions": float(index % 2), "trials": 2.0})
            )
            warehouse.events["user_engagement"].append(
                (unit, arm, ts, {"clicks": 1.0 + index % 4, "views": 5.0})
            )


def test_an_srm_that_opens_mid_series_is_persisted_look_by_look():
    """Every other fixture is balanced, so ``srm_flag`` is False and
    ``srm_pvalue`` 1.0 at every look — a snapshot writing those constants
    passed the whole gate (review finding). Here the gate opens partway."""
    warehouse, tables = build_context(TWO_ARMS)
    experiment = _experiment(TWO_ARMS)
    # at daily cadence a look's gate is the cohort as of the RUN that computed
    # it (RO-2): the early looks are computed by a scheduled run before the
    # late arrivals land, the rest by the next one
    _run(warehouse, tables, experiment, now_utc=START + timedelta(days=4))
    _late_arrivals(warehouse, "treatment", units=80, from_day=4)
    _run(warehouse, tables, experiment)

    assert_snapshot_matches_live(experiment, tables, project=PROJECT)
    _, rollups = tables.load_readout_snapshot(experiment.name)
    flags = {r["end_ts"]: bool(r["srm_flag"]) for r in rollups}
    assert any(flags.values()) and not all(flags.values()), flags
    assert len({r["srm_pvalue"] for r in rollups}) > 1


# ───────────────────────────────────────── leg 2: every door, at the latest look


@pytest.fixture(scope="module")
def doors():
    """Four arms under BH, then a re-tuned guardrail — so the readout carries
    the orphaned-series WARNING every door has to repeat."""
    warehouse, tables, _ = _fixture(FOUR_ARMS, correction="benjamini_hochberg")
    comparisons = json.loads(json.dumps(COMPARISONS))
    comparisons[2]["method"] = {"name": "ratio-delta", "params": {"test_type": "absolute"}}
    experiment = _experiment(FOUR_ARMS, correction="benjamini_hochberg", comparisons=comparisons)
    _run(warehouse, tables, experiment)

    loaded = load_experiment_readout(experiment, tables, project=PROJECT)
    assert loaded is not None
    door, door_rows = loaded
    assert door.warnings, "the fixture must carry a warning for this leg to test one"
    return warehouse, tables, experiment, door, door_rows


def test_the_door_is_the_live_readout_and_the_latest_look(doors):
    _, tables, experiment, door, _ = doors
    live = evaluate(experiment, live_rows(experiment, tables), project=PROJECT)
    assert jsonable(door.to_dict()) == jsonable(live.to_dict())

    readouts, rollups = tables.load_readout_snapshot(experiment.name)
    latest = max(r["end_ts"] for r in rollups)
    at_latest = {
        (r["metric"], r["name_1"], r["name_2"]): r for r in readouts if r["end_ts"] == latest
    }
    for verdict in door.verdicts:
        row = at_latest[(verdict.metric, verdict.name_1, verdict.name_2)]
        assert row["verdict"] == verdict.verdict
        assert row["pair_role"] == verdict.role
        assert json.loads(row["rationale"]) == list(verdict.rationale)
        assert json.loads(row["caveats"]) == list(verdict.caveats)
    by_metric = {r["metric"]: r for r in rollups if r["end_ts"] == latest}
    assert set(by_metric) == {r.metric for r in door.rollups}
    for rollup in door.rollups:
        row = by_metric[rollup.metric]
        assert (row["leader"], row["separation"]) == (rollup.leader, rollup.separation)
        assert json.loads(row["warnings"]) == list(door.warnings)
        assert bool(row["srm_flag"]) == door.srm_flag
        assert row["leaders_agree"] == door.leaders_agree


class _OneExperimentHandle:
    """The four things ``control.reads.get_readout`` asks of a ProjectHandle —
    so the MCP/`/api/v1` door runs for real over the in-memory tables."""

    def __init__(self, experiment, tables):
        self._experiment, self._tables = experiment, tables
        self.project, self.pool_wait = PROJECT, True

    def experiment_entry(self, name):
        return (Path("exp.yml"), self._experiment) if name == self._experiment.name else None

    def served_experiments(self):
        return [(Path("exp.yml"), self._experiment)]

    def require_pool(self):
        handle = self

        class _Pool:
            def checkout(self, *, wait):
                from contextlib import nullcontext
                from types import SimpleNamespace

                return nullcontext(SimpleNamespace(tables=handle._tables))

        return _Pool()


def test_mcp_get_readout_is_the_door(doors):
    _, tables, experiment, door, door_rows = doors
    reply = reads.get_readout(_OneExperimentHandle(experiment, tables), experiment.name)
    # the wire form is the control layer's (ISO-8601 UTC instants)
    assert reply["readout"] == to_jsonable(door.to_dict())
    assert reply["readout"]["warnings"] == list(door.warnings)
    assert reply["rows_read"] == len(door_rows)


def test_the_dashboard_row_repeats_the_door(doors):
    _, tables, experiment, door, _ = doors
    row = build_experiment_row(
        project_root=Path("/proj"),
        experiment_path=Path("/proj/experiments/exp.yml"),
        experiment=experiment,
        project=PROJECT,
        tables=tables,
        window_preset="all",
        now=NOW,
    )
    assert row["warnings"] == list(door.warnings)
    assert (row["srm_flag"], row["leaders_agree"]) == (door.srm_flag, door.leaders_agree)
    headline = next(r for r in door.rollups if r.metric == row["main_metric"])
    assert (row["leader"], row["separation"]) == (headline.leader, headline.separation)
    assert len(row["verdicts"]) == len(door.verdicts)
    by_pair = {(v.metric, v.name_1, v.name_2): v for v in door.verdicts}
    for cell in row["verdicts"]:
        verdict = by_pair[(cell["metric"], cell["pair"]["c"], cell["pair"]["t"])]
        assert (cell["verdict"], cell["role"]) == (verdict.verdict, verdict.role)
        assert cell["caveats"] == list(verdict.caveats)
    assert jsonable(row["rollups"]) == jsonable([r.to_dict() for r in door.rollups])


def test_the_notification_is_sent_off_the_door(doors):
    """The `abk run --notify` path, as the CLI wires it: the door's readout and
    the door's rows. One message per SHIP decision (m14 D7)."""
    _, _, experiment, door, door_rows = doors
    channel_class = _recording_channel_class()
    channel_class.sent = []
    complaints: list[str] = []
    original = dict(ChannelFactory.CHANNEL_TYPES)
    ChannelFactory.CHANNEL_TYPES["m18recording"] = channel_class
    try:
        dispatch_experiment_signals(
            experiment=experiment,
            readout=door,
            rows=door_rows,
            channels_cfg={"rec": NotificationChannelConfig(type="m18recording", label="rec")},
            project_name=PROJECT.name,
            states=None,
            echo=complaints.append,
        )
    finally:
        ChannelFactory.CHANNEL_TYPES.clear()
        ChannelFactory.CHANNEL_TYPES.update(original)
    assert not complaints, complaints
    ship = [v for v in door.verdicts if v.role == "vs_control"]
    sent = channel_class.sent
    assert len(sent) == len(ship)
    # field for field: each message is the payload the door's verdict makes
    renderer = channel_class()
    expected = [
        renderer.build_context(
            readout_data_from_verdict(
                experiment, verdict, door, project_name=PROJECT.name, rows=door_rows
            )
        )
        for verdict in ship
    ]
    assert jsonable(sent) == jsonable(expected)


def test_the_report_at_its_default_window_repeats_the_door(doors):
    _, tables, experiment, door, _ = doors
    report = build_report_payload(
        experiment, tables, project=PROJECT, metric_configs=METRICS, generated_at="fixed"
    )
    # the contract compares the report on verdicts and rollups: its warnings
    # are its own builder's (worded for a page), so it is held to naming the
    # same condition rather than to the door's sentence
    assert any("ctr" in w and "orphaned" in w for w in report["warnings"])
    assert jsonable(report["rollups"]) == jsonable([r.to_dict() for r in door.rollups])
    assert report["leaders_agree"] == door.leaders_agree
    assert len(report["verdicts"]) == len(door.verdicts)
    by_pair = {(v.metric, v.name_1, v.name_2): v for v in door.verdicts}
    for cell in report["verdicts"]:
        verdict = by_pair[(cell["metric"], cell["pair"]["c"], cell["pair"]["t"])]
        assert (cell["verdict"], cell["role"]) == (verdict.verdict, verdict.role)
        assert cell["rationale"] == list(verdict.rationale)
        assert cell["caveats"] == list(verdict.caveats)
        assert cell["significant"] == verdict.significant


# ────────────────────────────────────────── leg 3: reproduction against 0.10.2


@pytest.fixture(scope="module")
def golden() -> dict:
    captured = json.loads(GOLDEN_PATH.read_text())
    assert captured["abkit_version"] == "0.10.2", "the golden must come from the release"
    return captured


CAPTURES = {
    "two_arm": (TWO_ARMS, {}),
    "four_arm_bh": (FOUR_ARMS, {"correction": "benjamini_hochberg"}),
    "declared": (TWO_ARMS, "declared"),
}

#: RO-3's catalog additions — the only paths HEAD may add to a 0.10.2 surface.
#: Per capture, every one with its value: the first two captures declare no
#: readout knob (so each value is a default), ``declared`` declares every one.
CATALOG_ADDED = (
    "_ab_experiments[].stabilization_days",
    "_ab_experiments[].guardrail_policy",
    "_ab_experiments[].guardrail_correction",
    "_ab_experiments[].secondary_correction",  # 0.14.7; no capture declares it
    "_ab_experiments[].readout_config_id",
    "_ab_experiments[].owner",  # 0.14.11; no capture declares it
    "_ab_experiments[].external_id",  # 0.14.11; no capture declares it
    "_ab_experiments[].comparisons(json)[].desired_direction",
    "_ab_experiments[].comparisons(json)[].min_effect",
    "dashboard_row.regressed_guardrails",  # 0.14.14; no capture regresses one
)


def _expected_additions(name: str, experiment: ExperimentConfig) -> dict[str, Any]:
    declared = name == "declared"
    directions = ["increase", "decrease", "increase"] if declared else ["increase"] * 3
    min_effects = [DECLARED_MIN_EFFECT, None, None] if declared else [None] * 3
    expected: dict[str, Any] = {
        "_ab_experiments[0].stabilization_days": 3.0 if declared else 7.0,
        "_ab_experiments[0].guardrail_policy": "warn" if declared else "block",
        "_ab_experiments[0].guardrail_correction": "none" if declared else "inherit",
        "_ab_experiments[0].secondary_correction": "inherit",
        "_ab_experiments[0].readout_config_id": readout_config_id(experiment, PROJECT),
        "_ab_experiments[0].owner": None,
        "_ab_experiments[0].external_id": None,
        "dashboard_row.regressed_guardrails": [],
    }
    for index in range(3):
        prefix = f"_ab_experiments[0].comparisons(json)[{index}]"
        expected[f"{prefix}.desired_direction"] = directions[index]
        expected[f"{prefix}.min_effect"] = min_effects[index]
    return expected


def _diff(old: Any, new: Any, path: str, added: dict[str, Any], failures: list[str]) -> None:
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new)):
            child = f"{path}.{key}" if path else key
            if key not in new:
                failures.append(f"GONE {child}")
            elif key not in old:
                added[child] = new[key]
            else:
                _diff(old[key], new[key], child, added, failures)
    elif isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            failures.append(f"LENGTH {path}: {len(old)} → {len(new)}")
            return
        for index, (a, b) in enumerate(zip(old, new, strict=True)):
            _diff(a, b, f"{path}[{index}]", added, failures)
    elif isinstance(old, str) and isinstance(new, str) and old != new and old[:1] in "[{":
        try:
            parsed = json.loads(old), json.loads(new)
        except ValueError:
            failures.append(f"CHANGED {path}")
        else:
            _diff(*parsed, f"{path}(json)", added, failures)
    elif isinstance(old, float) and isinstance(new, float):
        if not (old == new or math.isclose(old, new, rel_tol=REL, abs_tol=0.0)):
            failures.append(f"MOVED {path}: {old!r} → {new!r}")
    elif old != new:
        failures.append(f"CHANGED {path}: {old!r} → {new!r}")


@pytest.mark.parametrize("name", sorted(CAPTURES))
def test_head_reproduces_the_release(golden, name):
    arms, overrides = CAPTURES[name]
    if overrides == "declared":
        overrides = declared_overrides()
    head = jsonable(capture_surface(arms, **overrides))
    released = golden[name]
    assert set(head) == set(released), "the capture's surface set itself moved"

    added: dict[str, Any] = {}
    failures: list[str] = []
    _diff(released, head, "", added, failures)
    assert not failures, failures[:20]

    normalized = {re.sub(r"\[\d+\]", "[]", path) for path in added}
    assert normalized == set(CATALOG_ADDED)
    experiment = _experiment(arms, **overrides)
    assert added == _expected_additions(name, experiment)


def test_the_capture_set_is_the_golden_set(golden):
    assert set(golden) - {"abkit_version"} == set(CAPTURES)


# ───────────────────────────────────────────── leg 4: staleness → a fresh rewrite


def _retuned_guardrail() -> list[dict]:
    comparisons = json.loads(json.dumps(COMPARISONS))
    comparisons[2]["method"] = {"name": "ratio-delta", "params": {"test_type": "absolute"}}
    return comparisons


def _knob_edit(warehouse, tables, experiment, monkeypatch):
    edited = _experiment(
        FOUR_ARMS, correction="benjamini_hochberg", readout={"stabilization_days": 3}
    )
    return edited, _run(warehouse, tables, edited)


def _redeclared_control(warehouse, tables, experiment, monkeypatch):
    assignment = experiment_payload(FOUR_ARMS)["assignment"]
    edited = _experiment(
        FOUR_ARMS, correction="benjamini_hochberg", assignment={**assignment, "control": "b"}
    )
    return edited, _run(warehouse, tables, edited)


def _narrowed_family(warehouse, tables, experiment, monkeypatch):
    edited = _experiment(FOUR_ARMS, correction="benjamini_hochberg", contrasts="vs_control")
    return edited, _run(warehouse, tables, edited)


def _metric_run(warehouse, tables, experiment, monkeypatch):
    """The late days' ctr facts are corrected in the warehouse and only that
    metric's tail is recomputed — so a NUMBER moves, not just the digest."""
    for index, (unit, arm, ts, values) in enumerate(warehouse.events["user_engagement"]):
        if arm == "b" and ts >= START + timedelta(days=4):
            warehouse.events["user_engagement"][index] = (
                unit,
                arm,
                ts,
                {**values, "clicks": values["clicks"] * 1.5},
            )
    looks = sorted({r["end_ts"] for r in tables.load_results(experiment.name)})
    outcome = _run(
        warehouse,
        tables,
        experiment,
        metric_filter="ctr",
        full_refresh_window=(looks[-3], looks[-1] + timedelta(days=1)),
    )
    assert outcome.results_written > 0
    return experiment, outcome


def _cleaned_orphan(warehouse, tables, experiment, monkeypatch):
    """What `abk clean --execute` does to a drifted series (`_clean_drift`)."""
    retuned = _experiment(
        FOUR_ARMS, correction="benjamini_hochberg", comparisons=_retuned_guardrail()
    )
    _run(warehouse, tables, retuned)
    _, rollups = tables.load_readout_snapshot(retuned.name)
    assert any("orphaned" in w for r in rollups for w in json.loads(r["warnings"]))
    tables.delete_results(
        retuned.name,
        metric="ctr",
        method_config_id=experiment.comparisons[2].method.method_config_id,
        mutations_sync=True,
    )
    return retuned, _run(warehouse, tables, retuned)


def _old_steps_then_default(warehouse, tables, experiment, monkeypatch):
    """The pre-0.11.0 scheduler string writes rows and leaves the snapshot."""
    old = [step for step in PipelineStep if step is not PipelineStep.READOUT]
    skipped = _run(warehouse, tables, experiment, steps=old)
    assert skipped.results_written > 0 and skipped.readout is None
    return experiment, _run(warehouse, tables, experiment)


def _readout_version_bump(warehouse, tables, experiment, monkeypatch):
    monkeypatch.setattr(readout_snapshot, "READOUT_VERSION", readout_snapshot.READOUT_VERSION + 1)
    outcome = _run(warehouse, tables, experiment)
    assert outcome.readout.startswith("rewrote")
    return experiment, outcome


def _vanished_look(warehouse, tables, experiment, monkeypatch):
    """The last look's rows deleted out from under the snapshot. Not one of the
    contract's seven, but the one path (`delete_readout_looks`) no other
    scenario reaches; readout-only, since a normal run would recompute it."""
    last = max(r["end_ts"] for r in tables.load_results(experiment.name))
    tables.delete_results(experiment.name, from_ts=last)
    outcome = _run(warehouse, tables, experiment, steps=[PipelineStep.READOUT])
    assert "1 vanished look(s) removed" in outcome.readout
    return experiment, outcome


STALENESS = {
    "knob_edit": _knob_edit,
    "redeclared_control": _redeclared_control,
    "narrowed_family": _narrowed_family,
    "metric_run": _metric_run,
    "cleaned_orphan": _cleaned_orphan,
    "old_steps_then_default": _old_steps_then_default,
    "readout_version_bump": _readout_version_bump,
    "vanished_look": _vanished_look,
}

#: The path each scenario must take. The fresh rewrite is the ORACLE's path, so
#: for the four rewrites the comparison proves the old rows left; the
#: incremental four are where "equals a fresh rewrite" is a real claim.
EXPECTED_MODE = {
    "knob_edit": "rewrote",
    "redeclared_control": "rewrote",
    "narrowed_family": "rewrote",
    "readout_version_bump": "rewrote",
    "metric_run": "re-evaluated",
    "cleaned_orphan": "re-evaluated",
    "old_steps_then_default": "re-evaluated",
    "vanished_look": "re-evaluated",
}


def _without_digest(snapshot):
    readouts, rollups = snapshot
    return readouts, [{k: v for k, v in r.items() if k != "input_digest"} for r in rollups]


@pytest.mark.parametrize("scenario", sorted(STALENESS))
def test_a_stale_snapshot_becomes_the_fresh_rewrite(scenario, monkeypatch):
    warehouse, tables = build_context(FOUR_ARMS)
    experiment = _experiment(FOUR_ARMS, correction="benjamini_hochberg")
    # a run stopped short of the horizon, so `old_steps_then_default` has looks
    # to write; every other scenario finishes the series before it edits
    _run(warehouse, tables, experiment, now_utc=NOW - timedelta(days=16))
    if scenario != "old_steps_then_default":
        _run(warehouse, tables, experiment)
    before = _snapshot(tables, experiment.name)

    current, outcome = STALENESS[scenario](warehouse, tables, experiment, monkeypatch)
    assert outcome.readout is not None
    assert outcome.readout.startswith(EXPECTED_MODE[scenario]), outcome.readout
    incremental = _snapshot(tables, current.name)
    assert _without_digest(incremental) != _without_digest(
        before
    ), "the scenario moved no decision field — it tests nothing"

    # the oracle: drop the snapshot and let a readout-only run write it whole
    tables.delete_readouts_before(current.name, datetime(9999, 1, 1))
    fresh_outcome = _run(warehouse, tables, current, steps=[PipelineStep.READOUT])
    assert fresh_outcome.readout.startswith("rewrote")
    assert _snapshot(tables, current.name) == incremental

    assert_snapshot_matches_live(current, tables, project=PROJECT)
    _assert_catalog_names_the_snapshot(tables, current)

"""`reads.web_state`: what the web shows for an experiment, in words an agent can read.

A person quotes the web to an agent ("winter_sale says Needs a fix"); the MCP
replies carry the same group, word and reason. The checks mirror
``web/src/platform/format.ts`` ``judge``, whose order these cases pin.
"""

from __future__ import annotations

from types import SimpleNamespace

from abkit.control.reads import WEB_GROUPS, web_state

NOW = 1_800_000_000_000
DAY = 86_400_000


def experiment(status="running", declared=True):
    return SimpleNamespace(
        status=status,
        comparisons=[SimpleNamespace(metric="spend", direction_declared=declared)],
    )


def row(**overrides):
    base = {
        "status": "running",
        "start_ts": NOW - 10 * DAY,
        "horizon_ts": NOW + 4 * DAY,
        "main_metric": "spend",
        "error": None,
        "verdict": "INCONCLUSIVE",
        "srm_flag": False,
        "guardrail_regressed": False,
        "regressed_guardrails": [],
        "insufficient": False,
        "is_horizon": False,
        "effect": 0.02,
        "leader": None,
        "verdicts": [{"pair": {"c": "control", "t": "target"}, "role": "vs_control"}],
    }
    return {**base, **overrides}


def test_a_regressed_safety_metric_is_needs_a_fix_and_names_only_that_metric():
    state = web_state(
        experiment(),
        row(
            guardrail_regressed=True,
            regressed_guardrails=[{"metric": "coin_spend_gift", "arm": "target"}],
        ),
        NOW,
    )
    assert (state["group"], state["label"], state["word"]) == (
        "fix",
        "Needs a fix",
        "Safety metric got worse",
    )
    assert "coin_spend_gift (in target) got significantly worse" in state["why"]


def test_the_checks_run_in_the_web_order():
    # a broken split outranks a regressed guardrail, an error outranks both
    both = row(srm_flag=True, guardrail_regressed=True)
    assert web_state(experiment(), both, NOW)["word"] == "On hold: split is off"
    assert web_state(experiment(), {**both, "error": "Boom"}, NOW)["word"] == "Couldn't compute"
    assert web_state(experiment(), row(verdict=None), NOW)["group"] == "running"
    assert web_state(experiment(), row(verdict="WIN"), NOW)["word"] == "Ship target"
    assert (
        web_state(experiment(declared=False), row(verdict="WIN"), NOW)["word"] == "target is higher"
    )
    assert web_state(experiment(), row(insufficient=True), NOW)["word"] == "Not enough data"
    assert web_state(experiment(), row(), NOW)["word"] == "Too early"
    assert web_state(experiment(), row(is_horizon=True), NOW)["word"] == "No clear winner"


def test_a_finished_experiment_is_finished_whatever_its_numbers_say():
    state = web_state(experiment("concluded"), row(status="concluded", srm_flag=True), NOW)
    assert (state["group"], state["label"]) == ("done", WEB_GROUPS["done"])
    assert state["word"] == "On hold: split is off"  # the word still says why


def test_running_past_its_planned_end_says_to_close_it():
    state = web_state(experiment(), row(horizon_ts=NOW - DAY, is_horizon=True), NOW)
    assert any("status: concluded" in note for note in state["notes"])
    assert web_state(experiment(), row(), NOW)["notes"] == []


def test_not_started_yet_is_upcoming():
    state = web_state(experiment(), row(start_ts=NOW + DAY, verdict=None), NOW)
    assert (state["group"], state["label"]) == ("soon", "Upcoming")

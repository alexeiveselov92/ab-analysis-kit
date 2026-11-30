"""``abk plan`` text output, byte for byte against the pre-APP-2 release (m17 APP-2).

APP-2 turns the planner into a library API and ``abk plan`` into a printer over
it. The DoD is that the text does not move, so every scenario here runs the real
command and compares its WHOLE output (and exit code) with a golden captured
from the code BEFORE the extraction. The tests in ``test_plan_command.py``
assert substrings. They would pass a reordered line, a changed number format or
a dropped note, and this file would not.

**Regenerate ONLY from a checkout whose planner predates the change under
test** (the m10/M13 window-golden discipline). Regenerating from HEAD makes the
gate compare HEAD with itself:

    ABK_REGEN_PLAN_GOLDEN=1 python -m pytest tests/cli/test_plan_golden.py

The project root is the only machine-specific string, and it is normalized.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import pytest
from click.testing import CliRunner

import abkit.config.profile as profile_mod
from abkit.cli.main import cli
from tests.e2e.test_first_run import SeedMirrorWarehouse

GOLDEN = Path(__file__).parent / "fixtures" / "plan_golden.json"
REGEN = os.environ.get("ABK_REGEN_PLAN_GOLDEN") == "1"
EXP = "example_signup_test"
BASE_CR = "example_signup_cr:prop=0.1,n=10000"
BASE_ARPU = "example_arpu:mean=12.5,std=30,n=8000,corr=0.6"

#: A three-arm experiment on an uneven split: per-contrast sizing, the binding
#: contrast and the unsized treatment-vs-treatment warning all render.
THREE_ARM = """\
name: three_arm
start_ts: 2024-07-01
horizon_ts: 2024-07-29
unit_key: user_id
cadence: 1d
timezone: Europe/Moscow
assignment:
  query_file: sql/example_assignment.sql
  variants: [control, b, c]
  expected_split: {control: 0.6, b: 0.3, c: 0.1}
alpha: 0.05
correction: bonferroni
comparisons:
  - metric: example_signup_cr
    is_main_metric: true
    min_effect: 0.04
    method: {name: z-test, params: {test_type: relative}}
  - metric: example_arpu
    is_guardrail: true
    method: {name: t-test, params: {test_type: absolute}}
"""

#: (name, setup, argv). setup: "fresh" (scaffold only), "ran" (after one
#: `abk run`), "sequential" (scaffold + sequential.enabled), "three_arm".
SCENARIOS: list[tuple[str, str, list[str]]] = [
    ("ran_mde", "ran", ["plan", "--select", EXP, "--mde", "0.05"]),
    ("ran_no_mde", "ran", ["plan", "--select", EXP]),
    ("ran_metric", "ran", ["plan", "--select", EXP, "--metric", "example_signup_cr"]),
    (
        "ran_alpha_power",
        "ran",
        ["plan", "--select", EXP, "--alpha", "0.01", "--power", "0.9", "--mde", "0.03"],
    ),
    ("fresh_no_baseline", "fresh", ["plan", "--select", EXP, "--mde", "0.05"]),
    ("fresh_override", "fresh", ["plan", "--select", EXP, "--mde", "0.05", "--baseline", BASE_CR]),
    (
        "fresh_overrides_rate",
        "fresh",
        [
            "plan",
            "--select",
            EXP,
            "--mde",
            "0.05",
            "--baseline",
            BASE_CR,
            "--baseline",
            BASE_ARPU,
            "--arrival-rate",
            "2000",
        ],
    ),
    (
        "fresh_infeasible",
        "fresh",
        [
            "plan",
            "--select",
            EXP,
            "--mde",
            "0.1",
            "--baseline",
            "example_signup_cr:prop=0.92,n=10000",
        ],
    ),
    ("fresh_history", "fresh", ["plan", "--select", EXP, "--mde", "0.05", "--from-history", "14d"]),
    (
        "fresh_history_override_rate",
        "fresh",
        [
            "plan",
            "--select",
            EXP,
            "--from-history",
            "7d",
            "--baseline",
            BASE_CR,
            "--arrival-rate",
            "500",
        ],
    ),
    ("ran_history", "ran", ["plan", "--select", EXP, "--mde", "0.05", "--from-history", "14d"]),
    (
        "sequential_asn",
        "sequential",
        [
            "plan",
            "--select",
            EXP,
            "--metric",
            "example_signup_cr",
            "--mde",
            "0.05",
            "--baseline",
            "example_signup_cr:prop=0.2,n=10000",
            "--arrival-rate",
            "4000",
        ],
    ),
    (
        "three_arm_mde",
        "three_arm",
        [
            "plan",
            "--select",
            "three_arm",
            "--baseline",
            BASE_CR,
            "--baseline",
            "example_arpu:mean=12.5,std=30,n=8000",
            "--arrival-rate",
            "3000",
        ],
    ),
    (
        "three_arm_no_mde",
        "three_arm",
        [
            "plan",
            "--select",
            "three_arm",
            "--metric",
            "example_arpu",
            "--baseline",
            "example_arpu:mean=12.5,std=30,n=8000",
            "--arrival-rate",
            "3000",
        ],
    ),
    # the cohort read behind the arrival rate fails for THIS experiment only: the
    # command reports one FAILED experiment and exits non-zero
    (
        "three_arm_cohort_failure",
        "three_arm",
        ["plan", "--select", "three_arm", "--baseline", BASE_CR],
    ),
    ("everything", "ran", ["plan", "--mde", "0.05"]),
    # refusals — the exit code and the error text are part of the contract
    ("err_unknown_metric", "ran", ["plan", "--select", EXP, "--metric", "nope"]),
    ("err_bad_alpha", "fresh", ["plan", "--select", EXP, "--alpha", "1.5"]),
    ("err_bad_power", "fresh", ["plan", "--select", EXP, "--power", "0"]),
    ("err_bad_mde", "fresh", ["plan", "--select", EXP, "--mde", "-1"]),
    ("err_bad_rate", "fresh", ["plan", "--select", EXP, "--arrival-rate", "0"]),
    ("err_bad_baseline", "fresh", ["plan", "--select", EXP, "--baseline", "nonsense"]),
    (
        "err_corr_on_ztest",
        "fresh",
        ["plan", "--select", EXP, "--baseline", "example_signup_cr:prop=0.1,n=100,corr=0.5"],
    ),
    ("err_bad_history", "fresh", ["plan", "--select", EXP, "--from-history", "36h"]),
    ("err_history_not_interval", "fresh", ["plan", "--select", EXP, "--from-history", "soon"]),
    ("nothing_selected", "fresh", ["plan", "--select", "nope"]),
]

runner = CliRunner()


def _prepare(setup: str, root: Path) -> None:
    if setup == "ran":
        result = runner.invoke(cli, ["run", "--select", EXP])
        assert result.exit_code == 0, result.output
    elif setup == "sequential":
        path = root / "experiments" / f"{EXP}.yml"
        path.write_text(
            path.read_text(encoding="utf-8")
            + "\nsequential:\n  enabled: true\n  scheme: always_valid\n",
            encoding="utf-8",
        )
    elif setup == "three_arm":
        (root / "experiments" / "three_arm.yml").write_text(THREE_ARM, encoding="utf-8")


def _capture(name: str, setup: str, argv: list[str], tmp_path: Path, monkeypatch) -> dict:
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    root = tmp_path / "demo"
    monkeypatch.chdir(root)
    warehouse = SeedMirrorWarehouse()
    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", lambda self: warehouse)
    import abkit.pipeline.driver as driver_mod

    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(2024, 8, 1))
    _prepare(setup, root)
    result = runner.invoke(cli, argv)
    return {
        "exit_code": result.exit_code,
        "output": result.output.replace(str(root), "<ROOT>"),
    }


def _golden() -> dict:
    if not GOLDEN.exists():
        return {}
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


@pytest.mark.parametrize(("name", "setup", "argv"), SCENARIOS, ids=[s[0] for s in SCENARIOS])
def test_plan_output_is_byte_identical(name, setup, argv, tmp_path, monkeypatch):
    captured = _capture(name, setup, argv, tmp_path, monkeypatch)
    if REGEN:
        golden = _golden()
        golden[name] = captured
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(golden, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
        pytest.skip("regenerated")
    expected = _golden().get(name)
    assert expected is not None, f"no golden for {name!r} — regenerate from a pre-change checkout"
    assert captured == expected


def test_the_golden_covers_exactly_the_scenarios():
    """A scenario added without a golden — or a golden left behind by a removed
    scenario — fails here rather than being skipped in silence."""
    if REGEN:
        pytest.skip("regenerating")
    assert set(_golden()) == {name for name, _setup, _argv in SCENARIOS}


def test_the_scenarios_exercise_what_they_claim():
    """The golden is only as strong as what it renders. Pin the features each
    family of scenarios exists to cover, so an edit that empties a scenario
    (a refusal where a sizing was meant) fails here, not invisibly."""
    if REGEN:
        pytest.skip("regenerating")
    golden = _golden()
    must = {
        "ran_mde": ["required", "achievable MDE", "power@MDE", "persisted @"],
        "fresh_overrides_rate": ["runtime ≈", "CUPED-deflated", "units/day/arm"],
        "fresh_infeasible": ["∞"],
        "fresh_history": ["history 14d", "POPULATION-wide"],
        "sequential_asn": ["sequential ASN ≈", "P(win by horizon)"],
        "three_arm_mde": ["ratio", "binding contrast", "treatment-vs-treatment", "guardrail"],
        "three_arm_no_mde": ["DIFFERENT allocation ratios"],
        "err_unknown_metric": ["not a comparison"],
    }
    for name, needles in must.items():
        for needle in needles:
            assert needle in golden[name]["output"], (name, needle)
    for name, entry in golden.items():
        if name.startswith("err_") or name.endswith("_failure"):
            assert entry["exit_code"] != 0, name
    assert "plan failed" in golden["three_arm_cohort_failure"]["output"]

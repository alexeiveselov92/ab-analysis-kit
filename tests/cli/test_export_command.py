"""``abk export`` over the ``abk init`` scaffold (m17 APP-7a).

The plumbing a library-level parity test cannot see: the real command
resolves the project, opens a READ-ONLY connection, writes the file and its
sidecar, and a later ``compare_file`` on what it wrote reproduces the row.
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from click.testing import CliRunner

import abkit.config.profile as profile_mod
from abkit.cli.main import cli
from abkit.local import compare_file, read_sidecar, settings_for
from tests.e2e.test_first_run import SeedMirrorWarehouse

runner = CliRunner()
EXP = "example_signup_test"
METRIC = "example_arpu"


@pytest.fixture
def scaffolded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    root = tmp_path / "demo"
    monkeypatch.chdir(root)
    warehouse = SeedMirrorWarehouse()
    opened: list[dict] = []

    def create_manager(self, **kwargs):
        opened.append(kwargs)
        return warehouse

    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", create_manager)
    import abkit.pipeline.driver as driver_mod

    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(2024, 8, 1))
    assert runner.invoke(cli, ["run", "--select", EXP]).exit_code == 0
    opened.clear()
    return root, warehouse, opened


def test_export_writes_a_certified_file_that_reproduces(scaffolded, tmp_path):
    root, _, opened = scaffolded
    out = tmp_path / "arpu.csv"
    result = runner.invoke(cli, ["export", "--select", EXP, "--metric", METRIC, "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert "certified — the file reproduces the persisted row" in result.output
    assert opened == [{"ensure_locations": False}]  # read-only: no CREATE … IF NOT EXISTS
    sidecar = read_sidecar(out)
    assert sidecar.settings == settings_for(root, EXP, METRIC)
    assert compare_file(out).reproduces_row is True
    from abkit.config import ExperimentConfig

    experiment = ExperimentConfig.from_yaml_file(root / "experiments" / f"{EXP}.yml")
    assert sidecar.end_ts == experiment.grid().cutoffs[-1].end_ts  # the LATEST computed


def test_at_picks_an_earlier_cutoff(scaffolded, tmp_path):
    root, _, _ = scaffolded
    from abkit.config import ExperimentConfig

    experiment = ExperimentConfig.from_yaml_file(root / "experiments" / f"{EXP}.yml")
    first = experiment.grid().cutoffs[0].end_ts
    out = tmp_path / "first.csv"
    result = runner.invoke(
        cli,
        [
            "export",
            "-s",
            EXP,
            "--metric",
            METRIC,
            "--at",
            f"{first:%Y-%m-%d %H:%M:%S}",
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads((tmp_path / "first.csv.abk.json").read_text())["end_ts"] == first.isoformat()


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        (["--at", "not-a-time"], "not an ISO timestamp"),
        (["--at", "2024-07-03"], "is a date"),
        (["--out", "/no/such/dir/x.csv"], "no such directory"),
        (["--at", "2024-07-03T00:00:00+03:00"], "naive UTC"),
        (["--at", "2024-07-03 07:13:00"], "is not a cutoff"),
        (["--metric", "nope"], "no metric 'nope'"),
    ],
)
def test_refusals_name_the_problem(scaffolded, tmp_path, args, needle):
    base = ["export", "-s", EXP, "--metric", METRIC, "--out", str(tmp_path / "x.csv")]
    for i in range(0, len(args), 2):
        flag = args[i]
        if flag in base:
            base[base.index(flag) + 1] = args[i + 1]
        else:
            base += args[i : i + 2]
    result = runner.invoke(cli, base)
    assert result.exit_code != 0
    assert needle in result.output


def test_a_wrong_suffix_is_refused_before_any_connection(scaffolded, tmp_path):
    _, _, opened = scaffolded
    result = runner.invoke(
        cli, ["export", "-s", EXP, "--metric", METRIC, "--out", str(tmp_path / "x.xlsx")]
    )
    assert result.exit_code != 0 and ".csv or a .parquet" in result.output
    assert opened == []


def test_a_missing_directory_is_refused_before_any_connection(scaffolded, tmp_path):
    _, _, opened = scaffolded
    result = runner.invoke(
        cli, ["export", "-s", EXP, "--metric", METRIC, "--out", str(tmp_path / "no" / "x.csv")]
    )
    assert result.exit_code != 0 and "no such directory" in result.output
    assert opened == []


def test_select_must_match_one_experiment(scaffolded, tmp_path):
    result = runner.invoke(
        cli, ["export", "-s", "nope", "--metric", METRIC, "--out", str(tmp_path / "x.csv")]
    )
    assert result.exit_code != 0 and "exactly one experiment" in result.output

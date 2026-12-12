"""The audience library (0.13.0): loading, refusals, and an experiment's reference to one."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from abkit.cli.main import cli
from abkit.config import load_audiences
from abkit.config.validator import validate_project_configs
from abkit.control import reads
from abkit.control.project import load_project

AUDIENCE = """\
name: {name}
description: Opened the paywall
owner: growth
tags: [paywall]
sql: |
  SELECT user_id AS unit_id, event_time AS entry_ts FROM {{{{ data_database }}}}.events
"""


def _write(root: Path, file: str, text: str) -> None:
    (root / "audiences").mkdir(exist_ok=True)
    (root / "audiences" / file).write_text(text)


def test_a_missing_folder_is_an_empty_library(tmp_path):
    assert load_audiences(tmp_path) == ({}, [])


def test_one_broken_file_is_listed_and_a_duplicate_drops_both(tmp_path):
    _write(tmp_path, "paywall.yml", AUDIENCE.format(name="paywall"))
    _write(tmp_path, "a.yml", AUDIENCE.format(name="twice"))
    _write(tmp_path, "b.yml", AUDIENCE.format(name="twice"))
    _write(tmp_path, "broken.yml", "name: broken\n")  # neither sql nor query_file
    audiences, problems = load_audiences(tmp_path)
    assert sorted(audiences) == ["paywall"]
    assert any("broken.yml" in p for p in problems)
    assert any("twice" in p for p in problems)


def test_a_query_file_outside_the_project_is_refused(tmp_path):
    _write(tmp_path, "out.yml", "name: out\nquery_file: ../../etc/passwd\n")
    audiences, _ = load_audiences(tmp_path)
    with pytest.raises(ValueError, match="outside"):
        audiences["out"].get_query_text(tmp_path)


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(cli, ["init", "demo"]).exit_code == 0
    root = tmp_path / "demo"
    _write(root, "paywall.yml", AUDIENCE.format(name="paywall"))
    return root


def _declare(root: Path, audience: str) -> None:
    path = root / "experiments" / "example_signup_test.yml"
    path.write_text(
        path.read_text().replace("timezone: UTC", f"timezone: UTC\naudience: {audience}")
    )


def test_an_experiment_naming_an_unknown_audience_fails_level_two(project):
    from abkit.config.project_config import ProjectConfig
    from abkit.config.validator import validate_level2

    _declare(project, "nobody")
    config = ProjectConfig.from_yaml_file(project / "abkit_project.yml")
    experiments, metrics = validate_project_configs(project, config)
    report = validate_level2(project, config, experiments, metrics)
    assert any("audience 'nobody'" in error for error in report.errors)


def test_the_doors_list_the_library_with_who_uses_it(project):
    _declare(project, "paywall")
    handle = load_project(project.resolve())
    listed = reads.list_audiences(handle)
    assert listed["audiences"][0]["name"] == "paywall"
    assert listed["audiences"][0]["used_by"] == ["example_signup_test"]
    # SQL only through a door that exposes it (the get_metric rule)
    assert "sql" not in reads.get_audience(handle, "paywall")
    handle.expose_sql = True
    assert "unit_id" in reads.get_audience(handle, "paywall")["sql"]

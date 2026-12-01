"""The stdio door's local file tools (m17 APP-7b): confined, exploratory, mapped errors."""

from __future__ import annotations

import os

import pytest
from test_local_parity import FAMILIES, _export, _setup

from abkit.control import InvalidRequestError, NotFoundError
from abkit.control.local_files import (
    MAX_SEGMENTS_CEILING,
    confine,
    get_file_info,
    query_file_comparison,
    query_file_segments,
)
from abkit.mcp.declarations import BY_NAME, for_door

LOCAL = ("get_file_info", "query_file_comparison", "query_file_segments")


@pytest.fixture
def root(tmp_path):
    metric, method = FAMILIES["stratified"]
    warehouse, tables, experiment = _setup(method, metric)
    files = tmp_path / "files"
    files.mkdir()
    _export(files, warehouse, tables, experiment, name="units.csv")
    return files


def test_the_local_tools_are_stdio_only_and_read_verbs():
    hosted = {t.name for t in for_door("hosted")}
    for name in LOCAL:
        assert name in {t.name for t in for_door("stdio")} and name not in hosted
        assert BY_NAME[name].read


def test_file_info_describes_the_file_and_its_sidecar(root):
    info = get_file_info(root, "units.csv")
    assert info["rows"] == 240 and info["arms"] == {"control": 120, "treatment": 120}
    assert info["columns"][:2] == ["unit", "variant"] and info["sidecar"]["metric"] == "arpu_x"
    assert info["path"] == "units.csv"


def test_comparison_is_exploratory_and_reproduces(root):
    result = query_file_comparison(root, "units.csv")
    assert result["exploratory"] is True and result["decision_valid"] is False
    assert result["reproduces_row"] is True


def test_segments_carry_a_multiplicity_note(root):
    result = query_file_segments(root, "units.csv", "stratum")
    assert len(result["segments"]) == 11 and "by chance" in result["note"]


@pytest.mark.parametrize("bad", ["../outside.csv", "/etc/passwd", "", "sub/../../x.csv"])
def test_a_path_outside_the_root_is_refused(root, bad):
    with pytest.raises(InvalidRequestError):
        query_file_comparison(root, bad)


def test_a_symlink_out_of_the_root_is_refused(root, tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("unit,variant,value\n")
    os.symlink(secret, root / "link.csv")
    with pytest.raises(InvalidRequestError, match="outside the files root"):
        get_file_info(root, "link.csv")


def test_a_sidecar_symlinked_out_of_the_root_is_refused(root, tmp_path):
    (root / "units.csv.abk.json").rename(tmp_path / "elsewhere.json")
    os.symlink(tmp_path / "elsewhere.json", root / "units.csv.abk.json")
    with pytest.raises(InvalidRequestError, match="sidecar"):
        query_file_comparison(root, "units.csv")


def test_a_covariate_file_outside_the_root_is_refused(root):
    with pytest.raises(InvalidRequestError, match="covariate_file"):
        query_file_comparison(root, "units.csv", covariate_file="../pre.csv")


def test_a_missing_file_is_not_found(root):
    with pytest.raises(NotFoundError):
        get_file_info(root, "nope.csv")


def test_a_local_refusal_reaches_the_agent_as_a_request_error(root):
    with pytest.raises(InvalidRequestError, match="no column 'platform'"):
        query_file_segments(root, "units.csv", "platform")


@pytest.mark.parametrize("value", [0, MAX_SEGMENTS_CEILING + 1, True, "5"])
def test_max_segments_is_bounded(root, value):
    with pytest.raises(InvalidRequestError, match="max_segments"):
        query_file_segments(root, "units.csv", "stratum", max_segments=value)


def test_confine_resolves_inside(root):
    assert confine(root, "units.csv") == (root / "units.csv").resolve()

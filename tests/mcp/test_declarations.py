"""The declaration table and the read-verb rule (m17 D4, APP-3 DoD).

A gateway's regex tool selector is the read-only ceiling. It is only reliable
if every read tool starts with a read verb, every write tool does not, and
what a door REGISTERS equals what the table DECLARES. detectkit's naming test
missed its proposal tools because it checked a hand-written list.
"""

from __future__ import annotations

import pytest

pytest.importorskip("mcp")

from abkit.control import ProjectRegistry, load_project  # noqa: E402
from abkit.mcp.declarations import (  # noqa: E402
    BOTH,
    READ_VERB_RE,
    TOOLS,
    ToolDecl,
    for_door,
    naming_violations,
)
from abkit.mcp.server import build_server  # noqa: E402


def test_the_table_obeys_the_read_verb_rule():
    assert naming_violations(TOOLS) == []


@pytest.mark.parametrize(
    ("tool", "needle"),
    [
        (ToolDecl("experiments", "x", True, "reader", BOTH), "must start with"),
        (ToolDecl("get_and_run", "x", False, "analyst", BOTH), "must not start with a read verb"),
        (ToolDecl("run_experiment", "x", False, "reader", BOTH), "role above reader"),
        (ToolDecl("get_x", "x", True, "reader", frozenset()), "no door"),
        (
            ToolDecl("propose_x", "x", False, "analyst", BOTH, proposals=True),
            "part of the write set",
        ),
    ],
)
def test_the_rule_bites(tool, needle):
    [problem] = naming_violations((tool,))
    assert needle in problem


def test_a_duplicate_name_bites():
    tool = TOOLS[0]
    assert any("twice" in p for p in naming_violations((tool, tool)))


@pytest.fixture
def registry(tmp_path):
    root = tmp_path / "p"
    (root / "experiments").mkdir(parents=True)
    (root / "abkit_project.yml").write_text("name: demo\ndefault_profile: d\n", encoding="utf-8")
    return ProjectRegistry([load_project(root)])


def _registered(server) -> dict:
    import anyio

    async def listing():
        return await server.list_tools()

    return {tool.name: tool for tool in anyio.run(listing)}


@pytest.mark.parametrize("door", ["stdio"])
def test_a_door_registers_exactly_what_the_table_declares(registry, door):
    registered = _registered(build_server(registry, door=door))
    assert set(registered) == {tool.name for tool in for_door(door)}
    for name, tool in registered.items():
        declared = next(t for t in TOOLS if t.name == name)
        assert tool.annotations.readOnlyHint is declared.read, name
        assert tool.description == declared.description
        if READ_VERB_RE.match(name):
            assert tool.annotations.readOnlyHint is True, name


def test_every_tool_is_served_by_some_door():
    assert all(tool.doors for tool in TOOLS)
    # every switch on (m17 D4): the write set is registered only under
    # --enable-writes, and a naming test that skipped it would miss it
    served = {t.name for t in for_door("stdio", writes=True, proposals=True)} | {
        t.name for t in for_door("hosted", writes=True, proposals=True)
    }
    assert served == {t.name for t in TOOLS}


def test_the_write_set_is_hosted_only_and_off_by_default():
    writes = {t.name for t in TOOLS if t.writes}
    assert writes == {
        "run_experiment",
        "run_validate",
        "preview_unlock",
        "unlock",
        "preview_clean",
        "clean",
        "get_job",
        "list_jobs",
        "refresh_project",
        *PROPOSALS,
    }
    assert not writes & {t.name for t in for_door("hosted")}  # off without the switch
    assert not writes & {t.name for t in for_door("hosted", proposals=True)}  # needs writes too
    assert not writes & {t.name for t in for_door("stdio", writes=True, proposals=True)}
    assert {t.name for t in TOOLS if t.destructive} == {
        "unlock",
        "clean",
        "propose_experiment_delete",
    }


PROPOSALS = {
    "get_experiment_source",
    "list_proposals",
    "propose_experiment_change",
    "propose_experiment_create",
    "preview_delete_experiment",
    "propose_experiment_delete",
}


def test_the_proposal_tools_need_the_second_switch():
    """--config-writes on top of --enable-writes (m17 APP-6): with writes alone a
    server lists the jobs and refresh, never a proposal tool."""
    assert {t.name for t in TOOLS if t.proposals} == PROPOSALS
    hosted_writes = {t.name for t in for_door("hosted", writes=True)}
    assert "refresh_project" in hosted_writes
    assert not hosted_writes & PROPOSALS
    assert PROPOSALS <= {t.name for t in for_door("hosted", writes=True, proposals=True)}


def test_the_instructions_say_whether_this_door_writes():
    """The hosted write door used to tell agents "Nothing here writes"."""
    import types

    from abkit.mcp.declarations import for_door
    from abkit.mcp.server import instructions_for

    read_only = instructions_for(None)
    assert "Nothing here writes" in read_only
    writes = instructions_for(types.SimpleNamespace(config_store=None))
    proposals = instructions_for(types.SimpleNamespace(config_store=object()))
    assert "Nothing here writes" not in writes and "propose_" not in writes
    assert "propose_experiment_" in proposals
    # every tool the text names is a declared hosted tool
    import re

    declared = {d.name for d in for_door("hosted", writes=True, proposals=True)}
    named = set(re.findall(r"`([a-z]+_[a-z_]+|unlock|clean)`", proposals)) - {"vs_control"}
    named = {n for n in named if not n.endswith("_")}
    assert named <= declared, named - declared

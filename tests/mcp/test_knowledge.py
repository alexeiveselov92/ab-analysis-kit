"""The project-free tools and a project-less ``abk mcp`` (the init-claude replacement).

A server started outside a project must still serve the guides, the config
check, the resources and the prompts, while every project tool says how to
open a project and the local file tools refuse without a files root.
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("mcp")

import anyio  # noqa: E402
from click.testing import CliRunner  # noqa: E402
from mcp.shared.memory import create_connected_server_and_client_session  # noqa: E402

from abkit import agent  # noqa: E402
from abkit.cli.main import cli  # noqa: E402
from abkit.control import ProjectRegistry  # noqa: E402
from abkit.control.registry import NO_PROJECT  # noqa: E402
from abkit.mcp.declarations import for_door  # noqa: E402
from abkit.mcp.knowledge import WORKFLOW_PROMPTS, get_config_check  # noqa: E402
from abkit.mcp.server import build_server  # noqa: E402


def _session(server, work):
    async def run():
        async with create_connected_server_and_client_session(server) as client:
            return await work(client)

    return anyio.run(run)


def test_a_project_less_server_serves_the_guides_and_explains_the_rest():
    server = build_server(ProjectRegistry([], allow_empty=True), files_root=False)

    async def work(client):
        tools = await client.list_tools()
        prompts = await client.list_prompts()
        resources = await client.list_resources()
        listing = await client.call_tool("list_projects", {})
        guide = await client.call_tool("get_guide", {"topic": "plan"})
        experiments = await client.call_tool("list_experiments", {})
        file_info = await client.call_tool("get_file_info", {"path": "a.csv"})
        prompt = await client.get_prompt("new_experiment", {"details": "button colour"})
        return tools, prompts, resources, listing, guide, experiments, file_info, prompt

    tools, prompts, resources, listing, guide, experiments, file_info, prompt = _session(
        server, work
    )
    assert {t.name for t in tools.tools} == {t.name for t in for_door("stdio")}
    assert {p.name for p in prompts.prompts} == {name for name, _ in WORKFLOW_PROMPTS.values()}
    assert len(resources.resources) == len(agent.load_guides())
    assert json.loads(listing.content[0].text)["note"] == NO_PROJECT
    assert json.loads(guide.content[0].text)["markdown"].startswith("# ")
    assert experiments.isError and NO_PROJECT in experiments.content[0].text
    assert file_info.isError and "--files-root" in file_info.content[0].text
    text = prompt.messages[0].content.text
    assert text.startswith("Follow this abkit workflow.") and text.endswith("button colour\n")


def test_every_workflow_has_a_prompt():
    workflows = {t for t, g in agent.load_guides().items() if g.kind == "workflow"}
    assert set(WORKFLOW_PROMPTS) == workflows


def test_the_config_check_answers_instead_of_raising(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(cli, ["init", "demo"]).exit_code == 0
    [experiment] = (tmp_path / "demo" / "experiments").rglob("*.yml")
    good = experiment.read_text(encoding="utf-8")
    out = get_config_check(good)
    assert out["valid"] is True and out["name"] == "example_signup_test", out
    bad = get_config_check(good.replace("variants:", "variantz:"))
    assert bad["valid"] is False and "variant" in bad["error"]
    metric = next((tmp_path / "demo" / "metrics").rglob("*.yml")).read_text(encoding="utf-8")
    assert get_config_check(metric, "metric")["valid"] is True
    assert get_config_check(metric)["valid"] is False  # a metric is not an experiment
    aliased = get_config_check("a: &x [1]\nb: *x\n")
    assert aliased["valid"] is False and "anchors" in aliased["error"]


def test_print_config_names_the_project_only_when_there_is_one(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    outside = json.loads(runner.invoke(cli, ["mcp", "--print-config"]).output)
    assert outside["mcpServers"]["abkit"]["args"][-1] == "mcp"
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    monkeypatch.chdir(tmp_path / "demo")
    inside = json.loads(runner.invoke(cli, ["mcp", "--print-config"]).output)
    assert inside["mcpServers"]["abkit"]["args"][-2:] == [
        "--project",
        str((tmp_path / "demo").resolve()),
    ]

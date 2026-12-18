"""``abk mcp`` end to end: a real MCP client session over the scaffolded project.

The m17 APP-3 DoD: an in-process MCP client calls every read tool over the
``abk init`` scaffold after one ``abk run``. It reads the same numbers the CLI
and the report print, and an expected refusal comes back as a tool error that
says why.
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("mcp")

import anyio  # noqa: E402
from click.testing import CliRunner  # noqa: E402
from mcp.shared.memory import create_connected_server_and_client_session  # noqa: E402

from abkit.cli.main import cli  # noqa: E402
from abkit.control import ProjectRegistry, load_project  # noqa: E402
from abkit.mcp.declarations import for_door  # noqa: E402
from abkit.mcp.server import build_server  # noqa: E402

runner = CliRunner()
EXP = "example_signup_test"
CR = "example_signup_cr"


@pytest.fixture
def served(seeded_demo):
    root, _warehouse = seeded_demo  # tests/conftest.py: init + one run, copied
    registry = ProjectRegistry([load_project(root)])
    return build_server(registry), registry, root


def call(server, calls: list[tuple[str, dict]]) -> list:
    """Run *calls* in ONE client session; return each CallToolResult."""

    async def session():
        results = []
        async with create_connected_server_and_client_session(server) as client:
            for name, arguments in calls:
                results.append(await client.call_tool(name, arguments))
        return results

    return anyio.run(session)


def payload(result) -> dict:
    assert not result.isError, result.content[0].text
    return json.loads(result.content[0].text)


def test_a_client_lists_exactly_the_declared_tools(served):
    server, _registry, _root = served

    async def listing():
        async with create_connected_server_and_client_session(server) as client:
            return await client.list_tools()

    tools = anyio.run(listing).tools
    assert {t.name for t in tools} == {t.name for t in for_door("stdio")}
    assert all(t.annotations.readOnlyHint for t in tools)


def test_every_read_tool_answers_over_the_protocol(served):
    server, _registry, _root = served
    results = call(
        server,
        [
            ("list_projects", {}),
            ("list_experiments", {}),
            ("get_experiment", {"name": EXP}),
            ("get_readout", {"name": EXP}),
            ("query_series", {"name": EXP, "metric": CR, "limit": 5}),
            ("get_calibration", {"name": EXP}),
            ("list_metrics", {}),
            ("get_metric", {"name": CR}),
            (
                "plan_experiment",
                {
                    "name": EXP,
                    "mde": 0.05,
                    "baselines": {CR: {"prop": 0.1, "n": 10000}},
                    "arrival_rate": 2000,
                },
            ),
        ],
    )
    (
        projects,
        experiments,
        experiment,
        readout,
        series,
        calibration,
        metrics,
        metric,
        plan,
    ) = map(payload, results)
    assert projects["default_project"] == "demo"
    [row] = experiments["experiments"]
    assert row["name"] == EXP and row["verdict"] in {"WIN", "LOSE", "FLAT", "INCONCLUSIVE"}
    assert row["start_ts"].endswith("Z") and "spark" not in row
    assert experiment["control"] == "control" and experiment["declared_pairs"] == [
        ["control", "treatment"]
    ]
    assert readout["readout"]["verdicts"][0]["role"] == "vs_control"
    assert series["pair"] == ["control", "treatment"]
    assert len(series["points"]) == 5 and series["truncated"] is True
    assert series["points"][-1]["end_ts"].endswith("Z")
    assert [c["metric"] for c in calibration["comparisons"]] == [CR, "example_arpu"]
    assert calibration["comparisons"][0]["state"] == "uncalibrated"
    assert {m["name"] for m in metrics["metrics"]} == {CR, "example_arpu"}
    assert "sql" not in metric  # not exposed by default
    cr = plan["comparisons"][0]
    assert cr["runtime"]["rate_control_per_day"] == 1000.0
    assert cr["required_n_total"] == 2 * cr["required_n_control"]


def test_the_readout_is_the_readouts(served):
    """The tool serializes ``evaluate()``; it does not re-derive a verdict."""
    server, registry, _root = served
    from abkit.notify.dispatch import load_experiment_readout

    handle = registry.get(None)
    with handle.require_pool().checkout() as slot:
        readout, _rows = load_experiment_readout(
            handle.experiment_entry(EXP)[1], slot.tables, project=handle.project
        )
    [result] = call(server, [("get_readout", {"name": EXP})])
    served_verdicts = payload(result)["readout"]["verdicts"]
    assert [v["verdict"] for v in served_verdicts] == [v.verdict for v in readout.verdicts]
    assert served_verdicts[0]["pvalue"] == pytest.approx(readout.verdicts[0].pvalue)


def test_drafts_and_candidates_plan_over_the_protocol(served):
    server, _registry, _root = served
    draft = {
        "variants": ["control", "treatment"],
        "start_ts": "2024-07-01",
        "duration_days": 14,
        "comparisons": [{"metric": CR, "is_main_metric": True}],
        "traffic_per_day": 1000,
    }
    planned, ranked = call(
        server,
        [
            (
                "plan_draft",
                {"draft": draft, "mde": 0.05, "baselines": {CR: {"prop": 0.1, "n": 10000}}},
            ),
            ("plan_metric_candidates", {"draft": draft, "metrics": ["example_arpu", CR]}),
        ],
    )
    planned = payload(planned)
    assert "-- abkit draft" in planned["draft"]["yaml"]
    assert planned["comparisons"][0]["method"] == "z-test"  # the fraction default
    assert [c["metric"] for c in payload(ranked)["candidates"]][:1] == ["example_arpu"]


@pytest.mark.parametrize(
    ("name", "arguments", "needle"),
    [
        ("get_readout", {"name": "nope"}, "unknown experiment 'nope'"),
        ("query_series", {"name": EXP, "metric": "nope"}, "not a comparison"),
        ("query_series", {"name": EXP, "metric": CR, "limit": 10_000}, "limit must be"),
        (
            "query_series",
            {"name": EXP, "metric": CR, "pair": ["treatment", "control"]},
            "declared pairs",
        ),
        ("get_metric", {"name": "nope"}, "unknown metric"),
        ("plan_experiment", {"name": EXP, "metric": "nope"}, "not a comparison"),
        ("plan_experiment", {"name": EXP, "power": 2}, "argument: power"),
        ("plan_draft", {"draft": {"variants": ["a"]}}, "invalid draft"),
        ("list_experiments", {"project": "other"}, "unknown project 'other'"),
        # people name experiments and metrics; an agent passing one as `project`
        # is told what it is instead of "unknown project" (an agent gave up on it)
        (
            "list_experiments",
            {"project": EXP},
            f"{EXP!r} is not a project: it is an experiment in project",
        ),
        (
            "list_experiments",
            {"project": CR},
            f"{CR!r} is not a project: it is a metric in project",
        ),
        ("get_readout", {"name": EXP[:-1]}, f"Did you mean {EXP!r}"),
        ("get_readout", {"name": CR}, "is a metric, not an experiment: query_metric_history"),
    ],
)
def test_an_expected_refusal_is_a_tool_error_that_says_why(served, name, arguments, needle):
    server, _registry, _root = served
    [result] = call(server, [(name, arguments)])
    assert result.isError
    assert needle in result.content[0].text


def test_sql_is_served_only_when_exposed(served):
    server, registry, _root = served
    registry.get(None).expose_sql = True
    [result] = call(server, [("get_metric", {"name": CR})])
    assert "SELECT" in payload(result)["sql"]


def test_abk_mcp_over_a_real_stdio_pipe(tmp_path, monkeypatch):
    """The command itself, in its own process: stdout carries ONLY the protocol.

    A stray print to stdout (a selection warning, the startup banner) would
    corrupt the JSON-RPC stream, and an in-process session cannot see that.
    No warehouse is needed for the tools called here.
    """
    import sys

    from mcp import StdioServerParameters
    from mcp.client.session import ClientSession
    from mcp.client.stdio import stdio_client

    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    root = tmp_path / "demo"
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-c",
            "import sys; sys.argv[0] = 'abk'; from abkit.cli.main import cli; cli()",
            "mcp",
            "--project",
            str(root),
            "--select",
            "no_such_experiment",  # a selection warning must go to stderr, not stdout
        ],
    )

    async def session():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                tools = await client.list_tools()
                projects = await client.call_tool("list_projects", {})
                return tools, projects

    tools, projects = anyio.run(session)
    assert {t.name for t in tools.tools} == {t.name for t in for_door("stdio")}
    listed = json.loads(projects.content[0].text)
    assert listed["projects"][0]["name"] == "demo"
    assert listed["projects"][0]["experiments"] == 0  # the selector matched nothing


def test_an_expected_refusal_reaches_the_agent_with_its_message(served):
    """FastMCP prefixes every tool error; what follows is the refusal, whole."""
    server, _registry, _root = served
    [result] = call(server, [("get_readout", {"name": "nope"})])
    assert result.isError
    assert result.content[0].text.endswith(
        ": unknown experiment 'nope'. Served: example_signup_test"
    )


def test_an_unexpected_failure_reaches_the_agent_as_its_type_only(served, monkeypatch, capsys):
    """A bug's message is unvetted text (a path, a warehouse value); the agent
    gets the type, the server's stderr gets the traceback."""
    server, _registry, _root = served
    from abkit.control import reads

    def boom(*_a, **_k):
        raise KeyError("/srv/secret/path.sql")

    monkeypatch.setattr(reads, "get_readout", boom)
    [result] = call(server, [("get_readout", {"name": EXP})])
    text = result.content[0].text
    assert result.isError
    assert "internal error (KeyError)" in text
    assert "/srv/secret" not in text
    assert "/srv/secret" in capsys.readouterr().err


def test_a_cut_series_keeps_the_most_recent_looks(served):
    server, _registry, _root = served
    short, full = call(
        server,
        [
            ("query_series", {"name": EXP, "metric": CR, "limit": 3}),
            ("query_series", {"name": EXP, "metric": CR, "limit": 500}),
        ],
    )
    short, full = payload(short), payload(full)
    assert full["truncated"] is False and full["total_looks"] == len(full["points"])
    assert short["points"] == full["points"][-3:]
    ends = [point["end_ts"] for point in full["points"]]
    assert ends == sorted(ends)


def test_nothing_but_the_protocol_reaches_stdout(tmp_path, monkeypatch, capsys):
    """The startup line and every selection warning go to stderr. A real stdio
    client silently skips a non-JSON stdout line, so the pipe test cannot see a
    stray print — this one can."""
    import abkit.mcp.server as server_mod

    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    capsys.readouterr()
    served_registries: list = []
    monkeypatch.setattr(
        server_mod, "run_stdio", lambda registry, **_kw: served_registries.append(registry)
    )
    from abkit.cli.commands.mcp import run_mcp

    run_mcp((str(tmp_path / "demo"),), ("no_such_experiment",), (), None, False)
    out, err = capsys.readouterr()
    assert served_registries and out == ""
    assert "no_such_experiment" in err

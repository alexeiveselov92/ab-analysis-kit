"""The APP-3 adversarial review, pinned (one test per finding that held).

- a "read-only" door issued DDL on its first connection;
- nothing kept stray stdout off the protocol;
- SQL, paths and connection details reached the agent through error text;
- `plan_metric_candidates` accepted a power of 5;
- two time frames lived under one key name;
- `list_projects` missed the contract's fields;
- several tests could not fail on two-arm data.
"""

from __future__ import annotations

import json
import math
import sys
import textwrap
from datetime import datetime, timezone

import numpy as np
import pytest

pytest.importorskip("mcp")

import anyio  # noqa: E402
from click.testing import CliRunner  # noqa: E402
from mcp.shared.memory import create_connected_server_and_client_session  # noqa: E402

import abkit.config.profile as profile_mod  # noqa: E402
from abkit.cli.main import cli  # noqa: E402
from abkit.control import ProjectRegistry, load_project  # noqa: E402
from abkit.control.serialize import to_jsonable  # noqa: E402
from abkit.mcp.declarations import for_door  # noqa: E402
from abkit.mcp.server import build_server  # noqa: E402
from tests.e2e.test_first_run import SeedMirrorWarehouse  # noqa: E402

runner = CliRunner()
EXP = "example_signup_test"
CR = "example_signup_cr"

THREE_ARM = """\
name: three
start_ts: 2024-07-01
horizon_ts: 2024-07-15
unit_key: user_id
cadence: 1d
timezone: Europe/Moscow
assignment:
  query_file: sql/example_assignment.sql
  variants: [b, c, control]
  control: control
  expected_split: {b: 0.4, c: 0.3, control: 0.3}
alpha: 0.05
correction: bonferroni
comparisons:
  - metric: example_signup_cr
    is_main_metric: true
    method: {name: z-test}
"""


@pytest.fixture
def scaffold(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    root = tmp_path / "demo"
    monkeypatch.chdir(root)
    (root / "experiments" / "three.yml").write_text(THREE_ARM, encoding="utf-8")
    warehouse = SeedMirrorWarehouse()
    opens: list[dict] = []

    def create(_self, **kwargs):
        opens.append(kwargs)
        return warehouse

    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", create)
    import abkit.pipeline.driver as driver_mod

    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(2024, 8, 1))
    assert runner.invoke(cli, ["run", "--select", EXP]).exit_code == 0
    opens.clear()
    registry = ProjectRegistry([load_project(root)])
    return build_server(registry), registry, root, opens


def call(server, calls):
    async def session():
        async with create_connected_server_and_client_session(server) as client:
            return [await client.call_tool(name, arguments) for name, arguments in calls]

    return anyio.run(session)


def ok(result) -> dict:
    assert not result.isError, result.content[0].text
    return json.loads(result.content[0].text)


# ── 1. no DDL on a door's connection ─────────────────────────────────────────


def test_a_door_opens_its_database_read_only(scaffold):
    server, _registry, _root, opens = scaffold
    ok(call(server, [("get_readout", {"name": EXP})])[0])
    assert opens == [{"ensure_locations": False}]


def test_a_read_only_clickhouse_open_issues_no_ddl(monkeypatch):
    import abkit.database.clickhouse_manager as ch

    executed: list[str] = []

    class Recorder:
        def __init__(self, **_kwargs):
            pass

        def execute(self, sql, *args, **kwargs):
            executed.append(sql)
            return []

    monkeypatch.setattr(ch, "Client", Recorder)
    ch.ClickHouseDatabaseManager(ensure_locations=False)
    assert executed == []
    ch.ClickHouseDatabaseManager()  # the ordinary open still ensures them
    assert any("CREATE DATABASE" in sql for sql in executed)


def test_a_read_only_sql_open_issues_no_ddl(monkeypatch):
    from abkit.database._sql_manager import SQLDatabaseManager as SqlDatabaseManager

    ensured: list[bool] = []
    monkeypatch.setattr(SqlDatabaseManager, "_connect", lambda self: object())
    monkeypatch.setattr(SqlDatabaseManager, "_ensure_locations", lambda self: ensured.append(True))
    SqlDatabaseManager(ensure_locations=False)
    assert ensured == []
    SqlDatabaseManager()
    assert ensured == [True]


# ── 2. stdout carries the protocol and nothing else ──────────────────────────

_NOISY_SERVER = textwrap.dedent(
    """
    import sys
    from abkit.control import reads
    real = reads.list_metrics
    def noisy(handle):
        print("STRAY" * 6000)  # > the 8 KB buffer: flushes WITHOUT a newline
        sys.stdout.write("more stray text")
        return real(handle)
    reads.list_metrics = noisy
    from abkit.cli.commands.mcp import run_mcp
    run_mcp((sys.argv[1],), (), (), None, False)
    """
)


def test_stray_stdout_during_a_tool_call_cannot_corrupt_the_protocol(tmp_path, monkeypatch):
    """Before the guard, a large stray print glued itself onto the next JSON
    message and the SDK client hung until its timeout."""
    from mcp import StdioServerParameters
    from mcp.client.session import ClientSession
    from mcp.client.stdio import stdio_client

    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", _NOISY_SERVER, str(tmp_path / "demo")],
        env={"PYTHONPATH": str(__import__("pathlib").Path(__file__).resolve().parents[2])},
    )

    async def session():
        with anyio.fail_after(30):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    first = await client.call_tool("list_metrics", {})
                    second = await client.call_tool("list_projects", {})
                    return first, second

    first, second = anyio.run(session)
    assert {m["name"] for m in json.loads(first.content[0].text)["metrics"]} >= {CR}
    assert json.loads(second.content[0].text)["count"] == 1


# ── 3. error text that can carry SQL, paths or credentials ───────────────────


def test_a_history_failure_is_withheld_unless_sql_is_exposed(scaffold):
    server, registry, root, _opens = scaffold
    (root / "metrics" / "broken.yml").write_text(
        "name: broken\ntype: sample\nunit_key: user_id\ncolumns: {variant: variant, value: v}\n"
        "query_file: sql/missing.sql\n",
        encoding="utf-8",
    )
    handle = registry.get(None)
    handle.reload()
    draft = {
        "variants": ["control", "treatment"],
        "start_ts": "2024-07-01",
        "duration_days": 14,
        "comparisons": [{"metric": CR, "is_main_metric": True}],
        "traffic_per_day": 100,
    }
    [ranking] = call(server, [("plan_metric_candidates", {"draft": draft, "metrics": ["broken"]})])
    reason = ok(ranking)["candidates"][0]["reason"]
    assert "missing.sql" not in reason and str(root) not in reason
    assert "details withheld" in reason
    handle.expose_sql = True
    [ranking] = call(server, [("plan_metric_candidates", {"draft": draft, "metrics": ["broken"]})])
    assert "missing.sql" in ok(ranking)["candidates"][0]["reason"]


def test_a_row_error_is_withheld_unless_sql_is_exposed(scaffold, monkeypatch):
    server, _registry, _root, _opens = scaffold
    import abkit.tuning.overview as overview

    def boom(*_args, **_kwargs):
        raise RuntimeError("SELECT * FROM prod_secret.payments")

    monkeypatch.setattr(overview, "_fill_row", boom)
    rows = ok(call(server, [("list_experiments", {})])[0])["experiments"]
    assert all("prod_secret" not in (row["error"] or "") for row in rows)
    assert rows[0]["error"].startswith("RuntimeError")


def test_a_connection_failure_never_quotes_the_driver(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0

    def refuse(_self, **_kwargs):
        raise ConnectionError("could not connect: host=10.0.0.5 user=svc password=hunter2")

    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", refuse)
    server = build_server(ProjectRegistry([load_project(tmp_path / "demo")]))
    [result] = call(server, [("get_readout", {"name": EXP})])
    assert result.isError
    text = result.content[0].text
    assert "hunter2" not in text and "10.0.0.5" not in text
    assert "ConnectionError" in text


# ── 4–6. bounds, time frames, the listing ─────────────────────────────────────


def test_candidates_refuse_an_out_of_range_power(scaffold):
    server, _registry, _root, _opens = scaffold
    draft = {
        "variants": ["control", "treatment"],
        "start_ts": "2024-07-01",
        "duration_days": 14,
        "comparisons": [{"metric": CR, "is_main_metric": True}],
        "traffic_per_day": 100,
    }
    [result] = call(
        server, [("plan_metric_candidates", {"draft": draft, "metrics": [CR], "power": 5})]
    )
    assert result.isError and "argument: power" in result.content[0].text


def test_every_timestamp_is_utc_with_z(scaffold):
    """A Moscow experiment: the declaration and the plan name ONE instant."""
    server, _registry, _root, _opens = scaffold
    declared, planned = call(
        server,
        [
            ("get_experiment", {"name": "three"}),
            (
                "plan_experiment",
                {"name": "three", "baselines": {CR: {"prop": 0.1, "n": 1000}}, "arrival_rate": 100},
            ),
        ],
    )
    declared, planned = ok(declared), ok(planned)
    assert declared["start"] == planned["start"] == "2024-06-30T21:00:00Z"
    assert declared["horizon"] == planned["horizon"]


def test_list_projects_carries_the_contract_fields(scaffold):
    server, _registry, _root, _opens = scaffold
    [project] = ok(call(server, [("list_projects", {})])[0])["projects"]
    assert project["backend"] == "clickhouse"
    assert project["tables_ready"] is True


@pytest.mark.parametrize(
    ("arguments", "needle"),
    [
        (
            {"name": EXP, "baselines": {"exmaple_signup_cr": {"prop": 0.1, "n": 100}}},
            "does not compare",
        ),
    ],
)
def test_an_agents_typo_is_refused_not_ignored(scaffold, arguments, needle):
    server, _registry, _root, _opens = scaffold
    [result] = call(server, [("plan_experiment", arguments)])
    assert result.isError and needle in result.content[0].text


def test_a_boolean_limit_is_refused(scaffold):
    from abkit.control import InvalidRequestError, reads

    _server, registry, _root, _opens = scaffold
    with pytest.raises(InvalidRequestError):
        reads.query_series(registry.get(None), EXP, CR, limit=True)


# ── 7. the fixtures that hid orientation and the alpha divisor ───────────────


def test_three_arms_with_a_declared_non_first_control(scaffold):
    """At two arms the default pair, the effective alpha and the raw alpha all
    coincide; here none of them does."""
    server, registry, _root, _opens = scaffold
    declared, series, calibration = call(
        server,
        [
            ("get_experiment", {"name": "three"}),
            ("query_series", {"name": "three", "metric": CR}),
            ("get_calibration", {"name": "three"}),
        ],
    )
    declared, series, calibration = ok(declared), ok(series), ok(calibration)
    # combinations over [b, c, control], re-oriented to the declared control: the
    # FIRST declared pair is a treatment pair, so "the first pair" is not the default
    assert declared["declared_pairs"] == [["b", "c"], ["control", "b"], ["control", "c"]]
    assert series["pair"] == ["control", "b"]
    [comparison] = calibration["comparisons"]
    assert comparison["alpha"] == pytest.approx(0.05 / 3)  # effective, not raw
    assert comparison["budget"] == pytest.approx(0.05 / 3 * 1.5)
    assert calibration["caveats"] == []  # no A/A runs, so nothing to caveat


@pytest.mark.parametrize("door", ["stdio", "hosted"])
def test_both_doors_register_exactly_their_declarations(scaffold, door):
    _server, registry, _root, _opens = scaffold

    async def listing():
        return await build_server(registry, door=door).list_tools()

    assert {tool.name for tool in anyio.run(listing)} == {t.name for t in for_door(door)}


class TestToJsonable:
    def test_non_finite_numbers(self):
        assert to_jsonable([math.nan, math.inf, -math.inf, 1.5]) == [None, "inf", "-inf", 1.5]

    def test_numpy_values(self):
        assert to_jsonable({"a": np.float64(2.5), "b": np.int64(3), "c": np.float64("nan")}) == {
            "a": 2.5,
            "b": 3,
            "c": None,
        }

    def test_datetimes_are_utc_with_z(self):
        naive = datetime(2024, 7, 1, 21, 0)
        aware = datetime(2024, 7, 2, 0, 0, tzinfo=__import__("zoneinfo").ZoneInfo("Europe/Moscow"))
        assert to_jsonable([naive, aware]) == ["2024-07-01T21:00:00Z", "2024-07-01T21:00:00Z"]
        assert to_jsonable(datetime(2024, 7, 1, 0, 0, 0, 250000, tzinfo=timezone.utc)).endswith(
            ".250Z"
        )

    def test_the_result_is_strict_json(self):
        json.dumps(to_jsonable({"x": (math.nan, np.float32(1.0), {1, 2})}), allow_nan=False)

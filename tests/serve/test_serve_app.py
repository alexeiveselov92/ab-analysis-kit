"""``abk serve`` end to end over HTTP (m17 APP-4 DoD), with Starlette's TestClient.

The app is built exactly as ``abk serve`` builds it: ``open_projects`` over the
scaffold after one ``abk run``, then ``build_app``. It is driven through its
real ASGI surface — the gate, both doors, the MCP transport and ``/api/v1``.
"""

from __future__ import annotations

import json
import threading
import time
import warnings
from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("mcp")

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from starlette.testclient import TestClient  # noqa: E402

from click.testing import CliRunner  # noqa: E402

import abkit.config.profile as profile_mod  # noqa: E402
from abkit.cli.main import cli  # noqa: E402
from abkit.serve.app import build_app  # noqa: E402
from abkit.serve.errors import ServeError  # noqa: E402
from abkit.serve.projects import open_projects  # noqa: E402
from abkit.serve.settings import ServeSettings  # noqa: E402
from tests.e2e.test_first_run import SeedMirrorWarehouse  # noqa: E402

runner = CliRunner()
EXP = "example_signup_test"
CR = "example_signup_cr"
MCP_TOKEN = "mcp-secret"
WEB_TOKEN = "web-secret"
ACCEPT = "application/json, text/event-stream"


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    project = tmp_path / "demo"
    monkeypatch.chdir(project)
    warehouse = SeedMirrorWarehouse()
    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", lambda self, **kw: warehouse)
    import abkit.pipeline.driver as driver_mod

    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(2024, 8, 1))
    assert runner.invoke(cli, ["run", "--select", EXP]).exit_code == 0
    return project


def _settings(root: Path, **overrides) -> ServeSettings:
    fields = {
        "projects": (root,),
        "mcp_token": MCP_TOKEN,
        "web_token": WEB_TOKEN,
        "mcp_identity_header": "X-Identity",
        "web_identity_header": "X-Identity",
        "tool_timeout": 10.0,
    }
    fields.update(overrides)
    return ServeSettings(**fields)


@pytest.fixture
def client_for(root):
    clients = []

    def make(**overrides):
        settings = _settings(root, **overrides)
        app = build_app(open_projects(settings), settings, log=lambda _line: None)
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)


def web(token: str = WEB_TOKEN, scheme: str = "Bearer", **extra) -> dict:
    return {"Authorization": f"{scheme} {token}", **extra}


def mcp_call(client, name: str, arguments: dict, token: str = MCP_TOKEN, **headers):
    body = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    return client.post(
        "/mcp",
        json=body,
        headers={"Authorization": f"Bearer {token}", "Accept": ACCEPT, **headers},
    )


# ── the gate ─────────────────────────────────────────────────────────────────


class TestGate:
    def test_health_needs_no_token_and_names_nothing(self, client_for):
        response = client_for().get("/health")
        assert response.status_code == 200
        assert set(response.json()) == {"status", "version"}

    @pytest.mark.parametrize(
        "headers",
        [{}, web(token="wrong"), web(scheme="Basic"), {"Authorization": "Bearer"}, web(token="")],
    )
    def test_a_missing_or_wrong_bearer_is_refused(self, client_for, headers):
        response = client_for().get("/api/v1/projects", headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Bearer")

    @pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER"])
    def test_the_scheme_is_case_insensitive(self, client_for, scheme):
        assert client_for().get("/api/v1/projects", headers=web(scheme=scheme)).status_code == 200

    def test_each_door_takes_only_its_own_token(self, client_for):
        client = client_for()
        assert client.get("/api/v1/projects", headers=web(token=MCP_TOKEN)).status_code == 401
        assert mcp_call(client, "list_projects", {}, token=WEB_TOKEN).status_code == 401
        assert mcp_call(client, "list_projects", {}).status_code == 200

    def test_a_door_without_a_token_is_closed(self, client_for):
        client = client_for(web_token=None)
        assert client.get("/api/v1/projects", headers=web(token="")).status_code == 401
        assert client.get("/api/v1/projects", headers=web(token=MCP_TOKEN)).status_code == 401

    def test_a_websocket_never_reaches_a_door(self, client_for):
        client = client_for()
        with pytest.raises(Exception):  # noqa: B017 — refused before accept, any transport error
            with client.websocket_connect("/mcp", headers=web(token=MCP_TOKEN)):
                pass


# ── /api/v1 ──────────────────────────────────────────────────────────────────


class TestApiV1:
    def test_the_routes_answer_with_the_reads(self, client_for):
        client = client_for()
        projects = client.get("/api/v1/projects", headers=web()).json()
        assert projects["projects"][0]["name"] == "demo"
        rows = client.get("/api/v1/projects/demo/experiments", headers=web()).json()
        assert rows["experiments"][0]["name"] == EXP
        readout = client.get(
            f"/api/v1/projects/demo/experiments/{EXP}/readout", headers=web()
        ).json()
        assert readout["readout"]["verdicts"][0]["role"] == "vs_control"
        series = client.get(
            f"/api/v1/projects/demo/experiments/{EXP}/series?metric={CR}&limit=3", headers=web()
        ).json()
        assert len(series["points"]) == 3 and series["pair"] == ["control", "treatment"]
        assert client.get("/api/v1/projects/demo/metrics", headers=web()).json()["count"] == 2

    @pytest.mark.parametrize(
        ("query", "needle"),
        [
            (f"metric={CR}&limt=3", "unknown query parameter 'limt'"),
            (f"metric={CR}&limit=3&limit=4", "given twice"),
            (f"metric={CR}&limit=three", "must be an integer"),
            ("", "'metric' is required"),
            (f"metric={CR}&pair=control", "two arm names"),
        ],
    )
    def test_query_strings_are_strict(self, client_for, query, needle):
        response = client_for().get(
            f"/api/v1/projects/demo/experiments/{EXP}/series?{query}", headers=web()
        )
        assert response.status_code == 400
        assert needle in response.json()["error"]

    def test_it_is_read_only(self, client_for):
        assert client_for().post("/api/v1/projects", headers=web()).status_code == 405

    def test_an_unknown_project_or_experiment_is_a_404(self, client_for):
        client = client_for()
        assert client.get("/api/v1/projects/nope/experiments", headers=web()).status_code == 404
        assert (
            client.get("/api/v1/projects/demo/experiments/nope", headers=web()).status_code == 404
        )
        assert client.get("/api/v1/nothing", headers=web()).status_code == 404

    def test_the_plan_route_takes_typed_parameters(self, client_for):
        response = client_for().get(
            f"/api/v1/projects/demo/experiments/{EXP}/plan?mde=0.05&arrival_rate=2000",
            headers=web(),
        )
        assert response.status_code == 200
        assert response.json()["comparisons"][0]["runtime"]["rate_control_per_day"] == 1000.0


# ── /mcp over HTTP ───────────────────────────────────────────────────────────


class TestMcpOverHttp:
    def test_a_tool_call_answers_json(self, client_for):
        response = mcp_call(client_for(), "get_readout", {"name": EXP})
        assert response.status_code == 200
        result = response.json()["result"]
        assert result["isError"] is False
        assert json.loads(result["content"][0]["text"])["readout"]["experiment"] == EXP

    def test_the_hosted_door_lists_its_declared_tools(self, client_for):
        from abkit.mcp.declarations import for_door

        response = client_for().post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}},
            headers={"Authorization": f"Bearer {MCP_TOKEN}", "Accept": ACCEPT},
        )
        names = {tool["name"] for tool in response.json()["result"]["tools"]}
        assert names == {t.name for t in for_door("hosted")}
        assert response.json()["id"] == 7  # an int id is echoed as an int


# ── bounds: timeout, budget ──────────────────────────────────────────────────


class TestBounds:
    def test_a_timeout_is_a_504_and_the_slot_comes_back(self, client_for, monkeypatch):
        """The call is abandoned at the timeout; its thread keeps the connection
        until the (here simulated) statement timeout ends the query."""
        import abkit.notify.dispatch as dispatch

        release = threading.Event()

        def slow(*_args, **_kwargs):
            release.wait(5)
            return None

        monkeypatch.setattr(dispatch, "load_experiment_readout", slow)
        client = client_for(tool_timeout=0.3, db_pool=1)
        started = time.monotonic()
        response = client.get(f"/api/v1/projects/demo/experiments/{EXP}/readout", headers=web())
        assert response.status_code == 504
        assert time.monotonic() - started < 3
        busy = client.get(
            f"/api/v1/projects/demo/experiments/{EXP}/series?metric={CR}", headers=web()
        )
        assert busy.status_code == 504 or "busy" in busy.json().get("error", "")
        release.set()
        time.sleep(0.3)
        again = client.get(
            f"/api/v1/projects/demo/experiments/{EXP}/series?metric={CR}", headers=web()
        )
        assert again.status_code == 200

    def test_an_mcp_timeout_is_a_tool_error(self, client_for, monkeypatch):
        import abkit.notify.dispatch as dispatch

        monkeypatch.setattr(dispatch, "load_experiment_readout", lambda *a, **k: time.sleep(2))
        result = mcp_call(client_for(tool_timeout=0.3), "get_readout", {"name": EXP}).json()[
            "result"
        ]
        assert result["isError"] is True
        assert "did not finish within 0.3s" in result["content"][0]["text"]

    def test_planning_is_budgeted_per_identity(self, client_for):
        client = client_for(plan_budget=1, anon_plan_budget=1)
        url = f"/api/v1/projects/demo/experiments/{EXP}/plan?arrival_rate=100"
        assert client.get(url, headers=web(**{"X-Identity": "a@x"})).status_code == 200
        spent = client.get(url, headers=web(**{"X-Identity": "a@x"}))
        assert spent.status_code == 400 and "budget" in spent.json()["error"]
        assert client.get(url, headers=web(**{"X-Identity": "b@x"})).status_code == 200
        assert client.get(url, headers=web()).status_code == 200  # anonymous, its own budget
        assert client.get(url, headers=web()).status_code == 400
        # the MCP door draws on the same budget
        result = mcp_call(
            client, "plan_experiment", {"name": EXP, "arrival_rate": 100}, **{"X-Identity": "a@x"}
        )
        assert result.json()["result"]["isError"] is True

    def test_reads_are_not_budgeted(self, client_for):
        client = client_for(plan_budget=0, anon_plan_budget=0)
        for _ in range(3):
            assert (
                client.get(f"/api/v1/projects/demo/experiments/{EXP}", headers=web()).status_code
                == 200
            )


# ── settings ─────────────────────────────────────────────────────────────────


class TestSettings:
    def test_no_token_and_no_insecure_flag_is_refused(self, tmp_path):
        with pytest.raises(ServeError, match="ABK_SERVE_MCP_TOKEN"):
            ServeSettings(projects=(tmp_path,))

    def test_one_shared_token_is_refused(self, tmp_path):
        with pytest.raises(ServeError, match="must differ"):
            ServeSettings(projects=(tmp_path,), mcp_token="x", web_token="x")

    def test_insecure_only_on_loopback(self, tmp_path):
        ServeSettings(projects=(tmp_path,), insecure_no_auth=True)
        with pytest.raises(ServeError, match="loopback"):
            ServeSettings(projects=(tmp_path,), insecure_no_auth=True, host="0.0.0.0")

    def test_the_connection_gets_a_statement_timeout_and_is_read_only(self, root, monkeypatch):
        opened: list[dict] = []
        timeouts: list[float] = []

        class Manager(SeedMirrorWarehouse):
            def set_statement_timeout(self, seconds):
                timeouts.append(seconds)
                return True

        def create(_self, **kwargs):
            opened.append(kwargs)
            return Manager()

        monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", create)
        registry = open_projects(_settings(root, tool_timeout=7.0))
        with registry.get(None).require_pool().checkout():
            pass
        assert opened == [{"ensure_locations": False}]
        assert timeouts == [7.0]
        assert registry.get(None).plan_limits.expose_errors is False


class TestGateUnit:
    """The gate driven directly: what reaches a door, for every scope type.

    Over a TestClient a forwarded websocket is closed by the MCP app anyway, so
    only a spy on the doors can show the gate refused it itself (m17 §7 item 1:
    detectkit's gate let every non-http scope through)."""

    def _gate(self):
        from abkit.serve.app import Gate

        reached: list[str] = []

        def door(name):
            async def app(scope, receive, send):
                reached.append(f"{name}:{scope['type']}")

            return app

        gate = Gate(mcp=door("mcp"), api=door("api"), mcp_token="m", web_token="w")
        return gate, reached

    def _run(self, gate, scope):
        import anyio

        sent: list[dict] = []

        async def receive():
            return {"type": "websocket.connect"}

        async def send(message):
            sent.append(message)

        anyio.run(gate, scope, receive, send)
        return sent

    def test_a_websocket_is_refused_before_any_door(self):
        gate, reached = self._gate()
        headers = [(b"authorization", b"Bearer m")]
        sent = self._run(gate, {"type": "websocket", "path": "/mcp", "headers": headers})
        assert reached == []
        assert sent == [{"type": "websocket.close", "code": 1008}]

    def test_an_unknown_scope_type_reaches_no_door(self):
        gate, reached = self._gate()
        self._run(gate, {"type": "something", "path": "/mcp", "headers": []})
        assert reached == []

    def test_only_lifespan_passes_untouched(self):
        gate, reached = self._gate()
        self._run(gate, {"type": "lifespan"})
        assert reached == ["mcp:lifespan"]


def test_the_command_hands_every_option_to_the_settings(tmp_path, monkeypatch):
    """`abk serve` → ServeSettings: every documented knob arrives, from flags AND
    from ABK_SERVE_* (a knob that reaches no setting is the m10 lesson)."""
    import dataclasses

    import abkit.serve.server as server_mod

    captured: list = []
    monkeypatch.setattr(server_mod, "run_serve", lambda settings, **_: captured.append(settings))
    monkeypatch.setenv("ABK_SERVE_MCP_TOKEN", "m")
    monkeypatch.setenv("ABK_SERVE_MAX_LOOKS", "77")
    monkeypatch.setenv("ABK_SERVE_PROJECTS", f"{tmp_path} {tmp_path}/other")
    result = runner.invoke(
        cli,
        ["serve", "--tool-timeout", "9", "--db-pool", "2", "--max-history-days", "30"],
    )
    assert result.exit_code == 0, result.output
    [settings] = captured
    assert settings.projects == (tmp_path, tmp_path / "other")
    assert (settings.tool_timeout, settings.db_pool) == (9.0, 2)
    assert (settings.max_history_days, settings.max_looks) == (30, 77)
    assert settings.mcp_token == "m" and settings.web_token is None
    documented = (Path(__file__).resolve().parents[2] / "docs/guides/serve.md").read_text()
    for field in dataclasses.fields(settings):
        if field.name in {
            "projects",
            "mcp_token",
            "web_token",
            "host",
            "port",
            "profile",
            "select",
            "exclude",
        }:
            continue
        assert f"--{field.name.replace('_', '-')}" in documented, field.name

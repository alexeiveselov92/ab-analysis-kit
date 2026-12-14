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
def root(seeded_demo) -> Path:
    project, _warehouse = seeded_demo  # tests/conftest.py: init + one run, copied
    return project


def _settings(root: Path, **overrides) -> ServeSettings:
    fields = {
        "projects": (root,),
        "mcp_token": MCP_TOKEN,
        "web_token": WEB_TOKEN,
        "mcp_identity_header": "X-Identity",
        "web_identity_header": "X-Identity",
        "tool_timeout": 60.0,  # generous: a loaded parallel run must not read as a timeout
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
        assert spent.status_code == 429 and "budget" in spent.json()["error"]
        assert spent.headers["retry-after"] == "60"
        # case-folded like the roles: a capitalised header is the same person
        assert client.get(url, headers=web(**{"X-Identity": "A@X"})).status_code == 429
        assert client.get(url, headers=web(**{"X-Identity": "b@x"})).status_code == 200
        assert client.get(url, headers=web()).status_code == 200  # anonymous, its own budget
        assert client.get(url, headers=web()).status_code == 429
        # the MCP door draws on the same budget
        result = mcp_call(
            client, "plan_experiment", {"name": EXP, "arrival_rate": 100}, **{"X-Identity": "a@x"}
        )
        assert result.json()["result"]["isError"] is True

    def test_a_no_copy_report_page_spends_the_budget(self, client_for):
        """The demo experiment is no-copy: its report snapshots the live cohort,
        a warehouse scan an anonymous loop must not get for free."""
        client = client_for(plan_budget=1, anon_plan_budget=1)
        page = f"/report/demo/{EXP}"
        assert client.get(page, headers=web()).status_code == 200
        spent = client.get(page, headers=web())
        assert spent.status_code == 429 and "budget" in spent.text
        assert spent.headers["retry-after"] == "60"
        assert client.get(page, headers=web(**{"X-Identity": "a@x"})).status_code == 200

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
            "settings_secret",  # env-only, like the tokens
            "confirm_secret",
            "git_token",
        }:
            continue
        assert f"--{field.name.replace('_', '-')}" in documented, field.name
    assert "ABK_SERVE_SETTINGS_SECRET" in documented
    assert "ABK_SERVE_CONFIRM_SECRET" in documented
    assert "ABK_SERVE_GIT_TOKEN" in documented


# ── the review round, pinned ─────────────────────────────────────────────────


class TestReviewPins:
    def test_a_full_pool_is_busy_at_once_not_a_queue(self, client_for, monkeypatch):
        """Before: every request parked a thread in the pool until its timeout,
        then ran its query for a client that already had a 504."""
        import abkit.notify.dispatch as dispatch

        release = threading.Event()
        monkeypatch.setattr(dispatch, "load_experiment_readout", lambda *a, **k: release.wait(5))
        client = client_for(tool_timeout=0.3, db_pool=1)
        assert (
            client.get(
                f"/api/v1/projects/demo/experiments/{EXP}/readout", headers=web()
            ).status_code
            == 504
        )
        started = time.monotonic()
        busy = client.get(
            f"/api/v1/projects/demo/experiments/{EXP}/series?metric={CR}", headers=web()
        )
        assert busy.status_code == 503 and busy.headers["retry-after"] == "5"
        assert time.monotonic() - started < 0.25  # at once, not after the timeout
        release.set()

    def test_abandoned_threads_are_capped(self, client_for, monkeypatch):
        import abkit.notify.dispatch as dispatch

        release = threading.Event()
        monkeypatch.setattr(dispatch, "load_experiment_readout", lambda *a, **k: release.wait(5))
        client = client_for(tool_timeout=0.2, db_pool=4, max_inflight=2)
        before = threading.active_count()
        url = f"/api/v1/projects/demo/experiments/{EXP}/readout"
        codes = [client.get(url, headers=web()).status_code for _ in range(6)]
        assert codes[:2] == [504, 504] and set(codes[2:]) == {503}
        assert threading.active_count() - before <= 2
        release.set()

    def test_get_on_the_stateless_mcp_endpoint_is_405(self, client_for):
        response = client_for().get(
            "/mcp", headers={"Authorization": f"Bearer {MCP_TOKEN}", "Accept": "text/event-stream"}
        )
        assert response.status_code == 405 and response.headers["allow"] == "POST"

    def test_a_doubled_identity_header_is_refused_on_both_doors(self, client_for):
        client = client_for()
        doubled = [
            ("Authorization", f"Bearer {WEB_TOKEN}"),
            ("X-Identity", "spoofed"),
            ("X-Identity", "real@gw"),
        ]
        assert client.get("/api/v1/projects", headers=doubled).status_code == 400
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        mcp_doubled = [
            ("Authorization", f"Bearer {MCP_TOKEN}"),
            ("Accept", ACCEPT),
            ("X-Identity", "a"),
            ("X-Identity", "b"),
        ]
        assert client.post("/mcp", json=body, headers=mcp_doubled).status_code == 400

    @pytest.mark.parametrize("value", ["nan", "inf", "-inf", "infinity"])
    def test_a_non_finite_number_is_a_400(self, client_for, value):
        response = client_for().get(
            f"/api/v1/projects/demo/experiments/{EXP}/plan?mde={value}", headers=web()
        )
        assert response.status_code == 400 and "finite" in response.json()["error"]

    def test_the_library_refuses_non_finite_mde_and_rate_too(self):
        from abkit.planning import PlanningError
        from abkit.planning.plan import PlanOptions, validate_options

        for options in (
            PlanOptions(mde=float("nan")),
            PlanOptions(mde=float("inf")),
            PlanOptions(arrival_rate=float("inf")),
        ):
            with pytest.raises(PlanningError):
                validate_options(options)

    @pytest.mark.parametrize("chunked", [False, True])
    def test_an_oversized_mcp_body_is_a_413(self, client_for, chunked):
        client = client_for(max_body=1000)
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"x": "y" * 5000}}
        ).encode()
        headers = {
            "Authorization": f"Bearer {MCP_TOKEN}",
            "Accept": ACCEPT,
            "Content-Type": "application/json",
        }
        content = iter([payload[:2000], payload[2000:]]) if chunked else payload
        assert client.post("/mcp", content=content, headers=headers).status_code == 413

    def test_a_timeout_raised_inside_the_work_is_not_the_doors_504(self, client_for, monkeypatch):
        import abkit.notify.dispatch as dispatch

        def socket_timeout(*_a, **_k):
            raise TimeoutError("driver socket timed out")

        monkeypatch.setattr(dispatch, "load_experiment_readout", socket_timeout)
        client = client_for(tool_timeout=30)
        response = client.get(f"/api/v1/projects/demo/experiments/{EXP}/readout", headers=web())
        assert response.status_code == 500 and "TimeoutError" in response.json()["error"]
        result = mcp_call(client, "get_readout", {"name": EXP}).json()["result"]
        assert result["isError"] and "did not finish" not in result["content"][0]["text"]

    def test_a_backend_that_rejects_the_statement_timeout_still_serves(
        self, root, monkeypatch, capsys
    ):
        class Rejecting(SeedMirrorWarehouse):
            def set_statement_timeout(self, seconds):
                raise RuntimeError("Unknown system variable 'max_execution_time'")

        monkeypatch.setattr(
            profile_mod.ProfileConfig, "create_manager", lambda self, **kw: Rejecting()
        )
        import abkit.control.project as project_mod

        monkeypatch.setattr(project_mod, "_UNBOUNDED_WARNED", set())
        registry = open_projects(_settings(root, db_pool=2))
        pool = registry.get(None).require_pool()
        with pool.checkout(), pool.checkout():
            pass
        err = capsys.readouterr().err
        assert err.count("no server-side statement timeout") == 1  # once, not per connection

    def test_the_mcp_door_reads_the_identity(self, client_for):
        """The MCP identity reader is live: with NO anonymous budget, a named
        caller still plans, and an anonymous one does not."""
        client = client_for(plan_budget=5, anon_plan_budget=0)
        named = mcp_call(
            client, "plan_experiment", {"name": EXP, "arrival_rate": 100}, **{"X-Identity": "a@x"}
        )
        anonymous = mcp_call(client, "plan_experiment", {"name": EXP, "arrival_rate": 100})
        assert named.json()["result"]["isError"] is False
        assert anonymous.json()["result"]["isError"] is True

    def test_serve_enables_eviction_and_withholds_sql_bearing_text(self, root, client_for):
        registry = open_projects(_settings(root, tool_timeout=5.0))
        handle = registry.get(None)
        assert handle.require_pool()._evict_after == 10.0  # noqa: SLF001
        assert (handle.expose_sql, handle.pool_wait) == (False, False)
        (root / "metrics" / "broken.yml").write_text(
            "name: broken\ntype: sample\nunit_key: user_id\ncolumns: {variant: variant, value: v}\n"
            "query_file: sql/missing.sql\n",
            encoding="utf-8",
        )
        draft = {
            "variants": ["control", "treatment"],
            "start_ts": "2024-07-01",
            "duration_days": 14,
            "comparisons": [{"metric": CR, "is_main_metric": True}],
            "traffic_per_day": 100,
        }
        result = mcp_call(
            client_for(), "plan_metric_candidates", {"draft": draft, "metrics": ["broken"]}
        )
        text = result.json()["result"]["content"][0]["text"]
        assert "missing.sql" not in text and "details withheld" in text


class TestSettingsSecret:
    def test_a_short_key_is_refused(self, root):
        with pytest.raises(ServeError, match="at least 32"):
            _settings(root, settings_secret="short")

    def test_a_key_equal_to_a_token_is_refused(self, root):
        with pytest.raises(ServeError, match="differ from both door tokens"):
            _settings(root, settings_secret=MCP_TOKEN * 8, mcp_token=MCP_TOKEN * 8)

    def test_the_key_never_appears_in_repr(self, root):
        settings = _settings(root, settings_secret="s" * 40)
        assert "s" * 40 not in repr(settings)

    def test_the_key_and_expose_sql_reach_every_handle(self, root):
        registry = open_projects(_settings(root, settings_secret="s" * 40, expose_sql=True))
        handle = registry.get(None)
        assert handle.settings_secret == b"s" * 40 and handle.expose_sql is True
        assert handle.errors_exposed is False  # --expose-sql never un-redacts errors here
        assert "s" * 40 not in repr(handle)

    def test_the_command_reads_the_key_from_the_environment_only(self, tmp_path, monkeypatch):
        import abkit.serve.server as server_mod

        captured: list = []
        monkeypatch.setattr(
            server_mod, "run_serve", lambda settings, **_: captured.append(settings)
        )
        monkeypatch.setenv("ABK_SERVE_MCP_TOKEN", "m")
        monkeypatch.setenv("ABK_SERVE_SETTINGS_SECRET", "k" * 40)
        result = runner.invoke(cli, ["serve", "--project", str(tmp_path), "--expose-sql"])
        assert result.exit_code == 0, result.output
        [settings] = captured
        assert settings.settings_secret == "k" * 40 and settings.expose_sql is True
        assert "--settings-secret" not in result.output


def test_the_hosted_door_does_not_serve_the_local_tools(client_for):
    """Over the wire, not just in the table: the hosted /mcp lists the server
    reads and NOT the tools that read the caller's files."""
    client = client_for()
    body = {"jsonrpc": "2.0", "id": "1", "method": "tools/list", "params": {}}
    reply = client.post(
        "/mcp", json=body, headers={"Authorization": f"Bearer {MCP_TOKEN}", "Accept": ACCEPT}
    )
    names = {tool["name"] for tool in reply.json()["result"]["tools"]}
    assert {"get_unit_query", "get_method_settings", "get_settings_check"} <= names
    assert not names & {"get_file_info", "query_file_comparison", "query_file_segments"}
    # and calling one anyway is an unknown tool, not a file read
    result = mcp_call(client, "get_file_info", {"path": "/etc/passwd"}).json()
    assert result.get("error") or result["result"]["isError"]


# ── links to the web ─────────────────────────────────────────────────────────


class TestWebLinks:
    """An agent told nothing about the web answered "abkit has no UI" and sent people
    to dashboards and raw YAML. With --public-url every experiment and metric reply
    carries its page, and the server's instructions say the web exists."""

    def test_replies_link_each_experiment_and_metric_to_its_page(self, client_for):
        client = client_for(public_url="https://ab.example.com/")
        rows = client.get("/api/v1/projects/demo/experiments", headers=web()).json()
        [row] = [r for r in rows["experiments"] if r["name"] == EXP]
        assert row["url"] == f"https://ab.example.com/#/e/{EXP}"
        assert rows["url"] == "https://ab.example.com/"
        metric = client.get(f"/api/v1/projects/demo/metrics/{CR}", headers=web()).json()
        assert metric["url"] == f"https://ab.example.com/#/metrics/{CR}"
        reply = mcp_call(client, "get_calibration", {"name": EXP}).json()["result"]
        assert json.loads(reply["content"][0]["text"])["url"].endswith(f"#/e/{EXP}/checks")

    def test_the_instructions_name_the_web_only_when_there_is_one(self, client_for):
        def instructions(client) -> str:
            body = {
                "jsonrpc": "2.0",
                "id": "1",
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"},
                },
            }
            headers = {"Authorization": f"Bearer {MCP_TOKEN}", "Accept": ACCEPT}
            return client.post("/mcp", json=body, headers=headers).json()["result"]["instructions"]

        assert "https://ab.example.com/" in instructions(
            client_for(public_url="https://ab.example.com")
        )
        plain = client_for()
        assert "browser" not in instructions(plain)
        rows = plain.get("/api/v1/projects/demo/experiments", headers=web()).json()
        assert all("url" not in r for r in rows["experiments"])

    @pytest.mark.parametrize(
        "bad", ["ab.example.com", "ftp://ab.example.com", "https://ab.example.com/?x=1"]
    )
    def test_a_public_url_that_is_not_an_address_is_refused(self, root, bad):
        with pytest.raises(ServeError, match="--public-url"):
            _settings(root, public_url=bad)

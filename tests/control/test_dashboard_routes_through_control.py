"""Every dashboard route calls the control layer — asserted at the surface.

The dashboard's own suite passing unchanged proves the layer reproduces the
routes. It cannot prove the routes still USE the layer: a route reverted to
its pre-APP-1 inline body would pass it just as well, and ``abk serve`` would
then drift from the page without a test noticing (the m14 DEC-3 lesson — a
seam is only a hold if the surface still calls it). So each layer entry is
replaced by a sentinel here, and the route must answer with the sentinel.
"""

from __future__ import annotations

import ast
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from abkit.config.experiment_config import ExperimentConfig
from abkit.config.project_config import ProjectConfig
from abkit.control import actions, queries
from abkit.database.internal_tables import InternalTablesManager
from abkit.tuning import dashboard_server
from abkit.tuning.dashboard_server import build_dashboard_server
from tests._helpers.fake_db import FakeDatabaseManager

EXPERIMENT_YML = """\
name: alpha
start_ts: 2026-01-01
horizon_ts: 2026-01-15
unit_key: user_id
assignment:
  query: SELECT 1
  variants: [control, treatment]
  expected_split: {control: 0.5, treatment: 0.5}
comparisons:
  - metric: revenue
    is_main_metric: true
    method: {name: t-test}
"""


@pytest.fixture
def served(tmp_path):
    path = tmp_path / "experiments" / "alpha.yml"
    path.parent.mkdir(parents=True)
    path.write_text(EXPERIMENT_YML, encoding="utf-8")
    tables = InternalTablesManager(FakeDatabaseManager())
    server, url = build_dashboard_server(
        project=ProjectConfig(name="demo", default_profile="dev"),
        project_root=tmp_path,
        experiments=[(path, ExperimentConfig.from_yaml_file(path))],
        tables=tables,
        echo=lambda _line: None,
    )
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.daemon = True
    thread.start()
    base, token = url.split("/?token=")
    yield server, base, token
    server.shutdown()
    server.server_close()
    server.jobs.shutdown()


def call(served, method: str, path: str, payload: dict | None = None, **query: str):
    _server, base, token = served
    params = urllib.parse.urlencode({"token": token, **query})
    data = None if method == "GET" else json.dumps(payload or {}).encode()
    req = urllib.request.Request(f"{base}{path}?{params}", data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode()
            return resp.status, (json.loads(body) if body.startswith("{") else body)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


SENTINEL = {"sentinel": True}

#: (layer module, function, method, path, body, query) — one per route that
#: answers JSON from the layer. The report route renders HTML and is checked
#: separately below.
ROUTES = [
    (queries, "experiment_row", "GET", "/api/stats/alpha", None, {"window": "all"}),
    (queries, "selection", "GET", "/api/experiments", None, {}),
    (queries, "list_jobs", "GET", "/api/jobs", None, {}),
    (queries, "job_snapshot", "GET", "/api/job/abc", None, {"offset": "0"}),
    (queries, "experiment_source", "GET", "/api/experiment-source/alpha", None, {}),
    (actions, "spawn_run", "POST", "/api/run", {"select": "alpha"}, {}),
    (actions, "spawn_unlock", "POST", "/api/unlock", {"select": "alpha"}, {}),
    (actions, "spawn_clean", "POST", "/api/clean", {"select": "alpha"}, {}),
    (actions, "spawn_explore", "POST", "/api/explore", {"select": "alpha"}, {}),
    (actions, "stop_job", "POST", "/api/job/abc/stop", {}, {}),
    (
        actions,
        "save_experiment",
        "POST",
        "/api/experiment/save",
        {"select": "alpha", "text": "name: alpha\n"},
        {},
    ),
    (actions, "create_experiment", "POST", "/api/experiment/create", {"text": "name: b\n"}, {}),
    (actions, "delete_experiment", "POST", "/api/experiment/delete", {"select": "alpha"}, {}),
    (actions, "reload_selection", "POST", "/api/reload", {}, {}),
]


@pytest.mark.parametrize(
    ("module", "function", "method", "path", "body", "query"),
    ROUTES,
    ids=[f"{row[2]} {row[3]}" for row in ROUTES],
)
def test_the_route_answers_with_what_the_layer_returns(
    served, monkeypatch, module, function, method, path, body, query
):
    seen: list[tuple] = []
    monkeypatch.setattr(module, function, lambda *a, **k: seen.append((a, k)) or SENTINEL)
    status, reply = call(served, method, path, body, **query)
    assert (status, reply) == (200, SENTINEL)
    assert len(seen) == 1
    assert seen[0][0][0] is served[0].handle  # the server's own handle


@pytest.mark.parametrize(
    ("function", "path", "body"),
    [
        (function, path, body)
        for module, function, method, path, body, _q in ROUTES
        if module is actions
    ],
)
def test_every_action_route_passes_the_local_web_actor(served, monkeypatch, function, path, body):
    seen: list = []
    monkeypatch.setattr(
        actions, function, lambda handle, actor, *a, **k: seen.append(actor) or SENTINEL
    )
    assert call(served, "POST", path, body)[0] == 200
    assert [(actor.identity, actor.via) for actor in seen] == [(None, "web")]


def test_the_report_route_bakes_the_layers_payload(served, monkeypatch):
    baked: list[dict] = []
    monkeypatch.setattr(queries, "report_payload", lambda handle, name: {"from": "layer"})
    monkeypatch.setattr(
        dashboard_server, "render_report_html", lambda payload: baked.append(payload) or "<p>ok"
    )
    assert call(served, "GET", "/experiment/alpha") == (200, "<p>ok")
    assert baked == [{"from": "layer"}]


def _routed_paths(dispatcher: str) -> set[str]:
    """Every literal path (or path prefix) *dispatcher* dispatches on.

    The same extraction as ``tests/tuning/test_dashboard_server.py``'s token
    gate: a module constant is RESOLVED, never matched by name.
    """
    source = Path(dashboard_server.__file__).read_text(encoding="utf-8")
    body = next(
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name == dispatcher
    )
    paths: set[str] = set()
    for node in ast.walk(body):
        if isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.Eq):
            right = node.comparators[0]
            if isinstance(right, ast.Constant) and isinstance(right.value, str):
                paths.add(right.value)
            elif isinstance(right, ast.Name):
                paths.add(getattr(dashboard_server, right.id))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "startswith"
            and node.args
            and isinstance(node.args[0], ast.Name)
        ):
            paths.add(getattr(dashboard_server, node.args[0].id))
    return paths


def test_the_routes_table_covers_every_routed_path():
    """A route added without a row here would be invisible to this file.

    ``/`` is the baked page (no layer call), and ``/experiment/`` is the
    report route checked by its own test above.
    """
    covered = {path for _m, _f, _method, path, _b, _q in ROUTES} | {"/experiment/alpha", "/"}
    routed = _routed_paths("_route_get") | _routed_paths("_route_post")
    assert len(routed) >= 12  # the extraction found the dispatchers' paths
    for prefix in routed:
        assert any(path.startswith(prefix) for path in covered), prefix


def test_the_layers_pool_is_the_servers_db_lock(served):
    server = served[0]
    with server.db_lock:
        assert server.handle.require_pool()._slots[0].lock.locked()  # noqa: SLF001


def test_project_files_are_untouched_by_a_stats_read(served):
    server = served[0]
    before = sorted(Path(server.project_root).rglob("*"))
    assert call(served, "GET", "/api/stats/alpha", window="all")[0] == 200
    assert sorted(Path(server.project_root).rglob("*")) == before

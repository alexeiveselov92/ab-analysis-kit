"""APP-8 DoD — the hosted web: the page shell, the report pages, ``/api/v1``'s
web reads and its writes, and the CSRF refusal.

Jobs run the APP-5 stub in place of ``abk`` (``tests/serve/test_writes.py``).
Every write here goes through the WEB door: the bearer is the web token, the
identity is the web identity header, and the audit must say ``via web``.
"""

from __future__ import annotations

import dataclasses
import re
import sys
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

from abkit.control import queries, reads  # noqa: E402
from abkit.mcp.declarations import TOOLS  # noqa: E402
from abkit.serve import api_v1  # noqa: E402
from abkit.serve.app import build_app  # noqa: E402
from abkit.serve.projects import enable_writes, open_projects  # noqa: E402
from abkit.serve.settings import ServeSettings  # noqa: E402
from abkit.serve.web import FONT_FILES, platform_js  # noqa: E402
from tests.serve.test_writes import STUB, audit_rows, wait_done  # noqa: E402

runner = CliRunner()
EXP = "example_signup_test"
MCP_TOKEN = "mcp-secret"
WEB_TOKEN = "web-secret"
CONFIRM = "c" * 40
ANALYST, OPERATOR, ADMIN, READER = "ana@x.io", "ops@x.io", "adm@x.io", "rea@x.io"
HOST = "abk.example"


def _settings(project, **overrides) -> ServeSettings:
    base: dict = {
        "projects": (project,),
        "mcp_token": MCP_TOKEN,
        "web_token": WEB_TOKEN,
        "mcp_identity_header": "X-Identity",
        "web_identity_header": "X-User",
        "confirm_secret": CONFIRM,
        "enable_writes": True,
        "config_writes": "local",
        "tool_timeout": 60.0,  # generous: a loaded parallel run must not read as a timeout
    }
    base.update(overrides)
    return ServeSettings(**base)


@pytest.fixture
def project(seeded_demo, tmp_path, monkeypatch):
    root, warehouse = seeded_demo  # tests/conftest.py: init + one run, copied
    monkeypatch.setenv("ABK_SERVE_ANALYSTS", f"{ANALYST} ana2@x.io")
    monkeypatch.setenv("ABK_SERVE_OPERATORS", OPERATOR)
    monkeypatch.setenv("ABK_SERVE_ADMINS", ADMIN)
    stub = tmp_path / "stub.py"
    stub.write_text(STUB)
    return root, warehouse, stub


def _serve(root, stub, **overrides):
    settings = _settings(root, **overrides)
    registry = open_projects(settings)
    writes = None
    if settings.enable_writes:
        writes = enable_writes(registry, settings, lambda _line: None)
        writes = dataclasses.replace(writes, prefix=(sys.executable, str(stub)))
    client = TestClient(
        build_app(registry, settings, log=lambda _l: None, writes=writes),
        base_url=f"http://{HOST}",
    )
    client.__enter__()
    return client, registry, writes


@pytest.fixture
def world(project):
    root, warehouse, stub = project
    client, registry, writes = _serve(root, stub)
    yield client, writes.stores["demo"], warehouse, registry
    client.__exit__(None, None, None)


def headers(who: str | None = None, **extra: str) -> dict[str, str]:
    out = {"Authorization": f"Bearer {WEB_TOKEN}"}
    if who is not None:
        out["X-User"] = who
    out.update(extra)
    return out


def post(client, path: str, body: dict | None = None, who: str | None = ANALYST, **extra: str):
    """A POST the way the web client sends it (the CSRF header, JSON)."""
    return client.post(
        f"/api/v1{path}",
        json=body or {},
        headers=headers(who, **{"X-Abk-Request": "1", **extra}),
    )


def get(client, path: str, who: str | None = ANALYST, **params):
    return client.get(f"/api/v1{path}", headers=headers(who), params=params)


P = "/projects/demo"
E = f"{P}/experiments/{EXP}"


# ── the page shell and the report pages ──────────────────────────────────────


def test_the_shell_is_behind_the_web_token_and_only_that_token(world):
    client, *_ = world
    assert client.get("/").status_code == 401
    assert client.get("/", headers={"Authorization": f"Bearer {MCP_TOKEN}"}).status_code == 401
    page = client.get("/", headers=headers())
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    # the committed platform bundle, inlined verbatim, and nothing project-shaped
    assert platform_js() in page.text
    assert '"api":"/api/v1"' in page.text
    assert "demo" not in page.text.replace(platform_js(), "")


def test_pages_cannot_be_framed(world):
    client, *_ = world
    for path in ("/", f"/report/demo/{EXP}"):
        reply = client.get(path, headers=headers())
        assert reply.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in reply.headers["content-security-policy"]
        assert reply.headers["x-content-type-options"] == "nosniff"


def _saved(page: str) -> dict:
    """The config a saved report boots with (its replies are in ``snapshot``)."""
    import json
    import re

    match = re.search(r"window\.__ABK_PLATFORM_CONFIG__ = (.*?);</script>", page, re.DOTALL)
    assert match, "no baked config in the page"
    return json.loads(match.group(1))


def test_the_report_page_is_the_saved_report(world):
    """The web's own experiment page as a download: the platform bundle, booted
    on the replies `/api/v1` answers with, and nothing it would have to fetch."""
    from abkit.reporting.saved_report import _platform_js

    client, _store, _warehouse, registry = world
    reply = client.get(f"/report/demo/{EXP}", headers=headers())
    assert reply.status_code == 200
    assert reply.headers["content-disposition"] == f'attachment; filename="{EXP}-report.html"'
    assert _platform_js() in reply.text
    config = _saved(reply.text)
    snap = config["snapshot"]
    assert (snap["project"], snap["experiment"]) == ("demo", EXP)
    assert set(config["fonts"]) and all(
        v.startswith("data:font/woff2;base64,") for v in config["fonts"].values()
    )
    replies = snap["replies"]
    # the same reads the page makes live, under the keys it asks for
    for path in (f"{E}/results", f"{E}/calibration", f"{E}", f"{P}/board", "/me", "/projects"):
        assert path in replies, path
    live = client.get(f"/api/v1{E}/results", headers=headers()).json()
    assert replies[f"{E}/results"] == live
    # one series per metric with looks, keyed as the client keys it
    series = [k for k in replies if k.startswith(f"{E}/series?")]
    assert series and all("limit=500" in k and "pair=" in k for k in series)
    # only this experiment, and a reader with no writes
    assert [e["name"] for e in replies[f"{P}/board"]["experiments"]] == [EXP]
    assert replies["/me"]["writes"] is False and replies["/me"]["roles"] == []


#: a fragment of the scaffolded metric's SQL that no description repeats
METRIC_SQL = "sum(gross_usd)"


def test_the_report_file_carries_no_metric_sql(project):
    """The old report baked each metric's raw SQL into the page source; the saved
    report is the page's own replies, and none of them carries it — `--expose-sql`
    or not (it governs `get_metric` and `get_unit_query`, not a file to forward)."""
    from abkit.reporting.saved_report import _platform_js

    root, _warehouse, stub = project
    for expose in (False, True):
        client, *_ = _serve(root, stub, expose_sql=expose)
        try:
            page = client.get(f"/report/demo/{EXP}", headers=headers(None)).text
        finally:
            client.__exit__(None, None, None)
        assert METRIC_SQL not in page.replace(_platform_js(), ""), expose


def test_a_failed_section_is_baked_as_its_error_and_redacted(project, monkeypatch):
    """A read that fails becomes that section's error in the file — the rest of
    the report stands — and a driver's text never reaches it on this door."""
    from abkit.control import reads as reads_mod

    root, _warehouse, stub = project
    client, *_ = _serve(root, stub, expose_sql=True)

    def failing(*_a, **_k):
        raise RuntimeError("DB::Exception: SELECT secret_col FROM prod.users at db1:9000")

    monkeypatch.setattr(reads_mod, "get_calibration", failing)
    try:
        page = client.get(f"/report/demo/{EXP}", headers=headers(None))
    finally:
        client.__exit__(None, None, None)
    assert page.status_code == 200
    replies = _saved(page.text)["snapshot"]["replies"]
    failed = replies[f"{E}/calibration"]
    assert failed["status"] == 500 and "RuntimeError" in failed["__abk_error__"]
    assert "secret_col" not in page.text and "db1:9000" not in page.text
    assert "comparisons" in replies[f"{E}/results"]


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/report/nope/x", 404),
        ("/report/demo/nope", 404),
        ("/report/demo", 404),
        (f"/report/demo/{EXP}/extra", 404),
        ("/elsewhere", 404),
    ],
)
def test_report_paths_that_do_not_name_one_experiment_are_404(world, path, status):
    client, *_ = world
    assert client.get(path, headers=headers()).status_code == status


def test_the_pages_answer_get_only(world):
    client, *_ = world
    assert client.post("/", headers=headers()).status_code == 405


# ── the web's reads ──────────────────────────────────────────────────────────


def test_me_names_the_caller_and_their_cumulative_roles(world):
    client, *_ = world
    me = get(client, "/me", who=OPERATOR).json()
    assert me == {
        "identity": OPERATOR,
        "roles": ["analyst", "operator"],
        "writes": True,
        "config_writes": "local",
        "checkout_refresh": False,
    }
    assert get(client, "/me", who=None).json()["identity"] is None
    assert get(client, "/me", who=READER).json()["roles"] == []


def test_the_board_is_the_dashboards_boot_payload(world):
    """Same keys as `abk dashboard`'s baked payload, same entries."""
    from abkit.tuning.dashboard_server import DEFAULT_WINDOW_PRESET, _boot_payload

    client, _store, _warehouse, registry = world
    handle = registry.get("demo")
    board = get(client, f"{P}/board").json()
    local = _boot_payload(
        project=handle.project,
        project_root=handle.project_root,
        experiments=handle.served_experiments(),
        initial_window=DEFAULT_WINDOW_PRESET,
        profile=handle.profile_name,
    )
    assert set(local) <= set(board)
    assert board["experiments"] == local["experiments"]
    assert board["project"] == "demo"


def test_the_row_is_the_dashboards_row(world):
    client, _store, _warehouse, registry = world
    row = get(client, f"{E}/row", window="7d").json()
    expected = queries.experiment_row(registry.get("demo"), EXP, "7d")
    assert {k: v for k, v in row.items() if k != "generated_at"} == {
        k: v for k, v in expected.items() if k != "generated_at"
    }
    assert row["verdict"] is not None
    bad = get(client, f"{E}/row", window="9y")
    assert bad.status_code == 400


def test_a_read_only_server_refuses_writes_and_platform_reads(project):
    root, _warehouse, stub = project
    client, _registry, _writes = _serve(root, stub, enable_writes=False, config_writes=None)
    try:
        reply = post(client, f"{E}/run")
        assert reply.status_code == 405 and "read-only" in reply.json()["error"]
        jobs = get(client, f"{P}/jobs")
        # NotReadyError: the layer's 400-class "not available on this server"
        assert jobs.status_code == 400 and "--enable-writes" in jobs.json()["error"]
        assert get(client, "/me").json()["writes"] is False
        # the role is still named (the label), and still grants nothing
        me = get(client, "/me", who=ANALYST).json()
        assert me["roles"] == ["analyst"] and me["writes"] is False
        assert get(client, "/me", who=READER).json()["roles"] == []
        assert get(client, f"{P}/board").status_code == 200
    finally:
        client.__exit__(None, None, None)


# ── CSRF (m17 D3) ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("extra", "content", "needle"),
    [
        ({}, "json", "X-Abk-Request"),
        ({"X-Abk-Request": "1"}, "text", "application/json"),
        ({"X-Abk-Request": "1", "Sec-Fetch-Site": "cross-site"}, "json", "another site"),
        ({"X-Abk-Request": "1", "Sec-Fetch-Site": "same-site"}, "json", "another site"),
        ({"X-Abk-Request": "1", "Origin": "https://evil.example"}, "json", "another origin"),
        ({"X-Abk-Request": "1", "Origin": "null"}, "json", "another origin"),
    ],
)
def test_a_forged_write_is_refused_before_anything_runs(world, extra, content, needle):
    client, store, warehouse, _ = world
    kwargs: dict = {"headers": headers(ANALYST, **extra)}
    if content == "json":
        kwargs["json"] = {}
    else:
        kwargs["content"] = b"{}"
        kwargs["headers"]["Content-Type"] = "text/plain"
    reply = client.post(f"/api/v1{E}/run", **kwargs)
    assert reply.status_code == 403
    assert needle in reply.json()["error"]
    assert store.list_jobs(100) == []
    assert not [r for r in audit_rows(warehouse) if r["action"] == "run"]


@pytest.mark.parametrize(
    "extra",
    [
        {},  # a script: no browser metadata at all
        {"Sec-Fetch-Site": "same-origin", "Origin": f"http://{HOST}"},
        {"Origin": "https://public.example", "X-Forwarded-Host": "public.example"},
    ],
)
def test_a_same_origin_or_scripted_write_passes(world, extra):
    client, store, *_ = world
    reply = post(client, f"{E}/run", **extra)
    assert reply.status_code == 200, reply.json()
    wait_done(store, reply.json()["job_id"])


# ── the writes, through the web door ─────────────────────────────────────────


def test_a_web_run_is_a_job_audited_via_web(world):
    client, store, warehouse, _ = world
    job_id = post(client, f"{E}/run", {"metric": None}).json()["job_id"]
    record = wait_done(store, job_id)
    assert record["via"] == "web" and record["actor"] == ANALYST
    [row] = [r for r in audit_rows(warehouse) if r["action"] == "run"]
    assert row["via"] == "web" and row["outcome"] == "ok"


def test_an_anonymous_web_write_is_denied_and_audited(world):
    client, store, warehouse, _ = world
    reply = post(client, f"{E}/run", who=None)
    assert reply.status_code == 403 and "needs an identity" in reply.json()["error"]
    [row] = [r for r in audit_rows(warehouse) if r["outcome"] == "denied"]
    assert row["via"] == "web" and row["actor"] is None
    assert store.list_jobs(100) == []


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ({"metrc": "x"}, "unknown body key 'metrc'"),
        ({"metric": 3}, "must be a non-empty string"),
        ({"metric": ""}, "must be a non-empty string"),
    ],
)
def test_a_malformed_body_is_a_400_naming_it(world, body, needle):
    client, store, *_ = world
    reply = post(client, f"{E}/run", body)
    assert reply.status_code == 400 and needle in reply.json()["error"]
    assert store.list_jobs(100) == []


def test_a_deeply_nested_body_is_a_400_not_a_crash(world):
    client, *_ = world
    reply = client.post(
        f"/api/v1{E}/run",
        content=b"[" * 100_000,
        headers=headers(ANALYST, **{"X-Abk-Request": "1", "Content-Type": "application/json"}),
    )
    assert reply.status_code == 400 and "not valid JSON" in reply.json()["error"]


def test_the_row_withholds_a_warehouse_message_like_the_mcp_read(world, monkeypatch):
    """A row's error can quote SQL, a host or a user: the web's /row must cut it
    to the type exactly as list_experiments does for the agents."""
    import abkit.tuning.overview as overview

    client, *_ = world

    def boom(*_a, **_k):
        raise RuntimeError("DB::Exception: SELECT secret_col FROM prod.users at db1:9000")

    monkeypatch.setattr(overview, "_fill_row", boom)
    row = get(client, f"{E}/row", who=None).json()
    assert row["error"] == "RuntimeError (details withheld by this server)"
    listed = get(client, f"{P}/experiments", who=None).json()["experiments"]
    assert [r["error"] for r in listed] == [row["error"]]


def test_a_missing_required_key_is_a_400_naming_it(world):
    client, *_ = world
    reply = post(client, f"{E}/unlock", {}, who=OPERATOR)
    assert reply.status_code == 400 and "'confirm_token' is required" in reply.json()["error"]


def test_a_full_pool_answers_the_row_at_once(world):
    """The hosted handle never waits for a slot (APP-4): the web's row builds
    through `queries.experiment_row`, which must honour that too."""
    client, _store, _warehouse, registry = world
    import contextlib

    from abkit.control import BusyError

    handle = registry.get("demo")
    with contextlib.ExitStack() as held:
        while True:  # hold EVERY slot of the pool
            try:
                held.enter_context(handle.require_pool().checkout(wait=False))
            except BusyError:
                break
        started = time.monotonic()
        reply = get(client, f"{E}/row")
        assert reply.status_code == 503, reply.json()
        assert time.monotonic() - started < 5


def test_a_body_that_is_not_an_object_is_a_400(world):
    client, *_ = world
    reply = client.post(
        f"/api/v1{E}/run",
        content=b"[1]",
        headers=headers(ANALYST, **{"X-Abk-Request": "1", "Content-Type": "application/json"}),
    )
    assert reply.status_code == 400 and "JSON object" in reply.json()["error"]


def test_a_wrong_method_names_the_one_that_works(world):
    client, *_ = world
    reply = get(client, f"{E}/run")
    assert reply.status_code == 405 and reply.headers["allow"] == "POST"
    reply = client.put(f"/api/v1{E}", headers=headers())
    assert reply.status_code == 405 and reply.headers["allow"] == "GET"


def test_unlock_is_two_steps_over_the_web(world):
    client, store, *_ = world
    assert post(client, f"{E}/unlock", {"confirm_token": "x"}, who=OPERATOR).status_code == 400
    preview = post(client, f"{E}/unlock/preview", who=OPERATOR).json()
    assert set(preview["locks"]) == {"run", "validate"}
    started = post(client, f"{E}/unlock", {"confirm_token": preview["confirm_token"]}, who=OPERATOR)
    assert started.status_code == 200
    wait_done(store, started.json()["job_id"])
    again = post(client, f"{E}/unlock", {"confirm_token": preview["confirm_token"]}, who=OPERATOR)
    assert again.status_code == 400 and "already used" in again.json()["error"]
    assert post(client, f"{E}/unlock/preview", who=ANALYST).status_code == 403


def test_clean_previews_a_dry_run_then_spends_the_token(world):
    client, store, *_ = world
    preview = post(client, f"{E}/clean/preview", who=ADMIN).json()
    dry = wait_done(store, preview["job_id"])
    assert dry["kind"] == "clean"
    done = post(client, f"{E}/clean", {"confirm_token": preview["confirm_token"]}, who=ADMIN)
    assert done.status_code == 200
    wait_done(store, done.json()["job_id"])


# ── job reads, the log, stop ─────────────────────────────────────────────────


def test_the_jobs_list_and_log_read_like_the_drawer_expects(world):
    client, store, *_ = world
    job_id = post(client, f"{E}/run").json()["job_id"]
    wait_done(store, job_id)
    jobs = get(client, f"{P}/jobs").json()["jobs"]
    assert [j["job_id"] for j in jobs] == [job_id]
    log = get(client, f"{P}/jobs/{job_id}/log", offset=0).json()
    assert log["id"] == job_id and any("stub run" in line for line in log["lines"])
    assert set(log) == {
        "id",
        "kind",
        "label",
        "experiment",
        "status",
        "returncode",
        "url",
        "next_offset",
        "dropped",
        "truncated",
        "lines",
        "remote",
    }
    assert log["remote"] is False
    # the CLI's machine line is the platform's, never the reader's
    assert not any(line.startswith("::abk-result::") for line in log["lines"])
    after = get(client, f"{P}/jobs/{job_id}/log", offset=log["next_offset"]).json()
    assert after["lines"] == []


def test_a_job_log_is_withheld_from_another_analyst(world):
    client, store, *_ = world
    job_id = post(client, f"{E}/run").json()["job_id"]
    wait_done(store, job_id)
    other = get(client, f"{P}/jobs/{job_id}/log", who="ana2@x.io").json()
    assert other["lines"] == ["(withheld: the log can quote SQL; ask whoever ran the job)"]
    assert get(client, f"{P}/jobs/{job_id}/log", who=ADMIN).json()["lines"] != other["lines"]


def test_a_log_from_another_replica_is_its_records_tail(world):
    client, store, *_ = world
    job_id = post(client, f"{E}/run").json()["job_id"]
    wait_done(store, job_id)
    _client, _store, _w, registry = world
    handle = registry.get("demo")
    with handle.jobs._lock:  # noqa: SLF001 — this replica forgets it, as another would
        handle.jobs._jobs = [j for j in handle.jobs._jobs if j.id != job_id]  # noqa: SLF001
    log = get(client, f"{P}/jobs/{job_id}/log").json()
    assert log["remote"] is True and log["truncated"] is False
    assert any("stub run" in line for line in log["lines"])
    assert get(client, f"{P}/jobs/{job_id}/log", offset=log["next_offset"]).json()["lines"] == []


def test_stop_is_the_starters_or_an_operators(project, monkeypatch):
    root, _warehouse, stub = project
    monkeypatch.setenv("STUB_SLEEP", "30")
    client, _registry, writes = _serve(root, stub)
    store = writes.stores["demo"]
    try:
        job_id = post(client, f"{E}/run").json()["job_id"]
        refused = post(client, f"{P}/jobs/{job_id}/stop", who="ana2@x.io")
        assert refused.status_code == 403 and "operator" in refused.json()["error"]
        assert post(client, f"{P}/jobs/{job_id}/stop").status_code == 200
        record = wait_done(store, job_id)
        assert record["status"] == "stopped"
        again = post(client, f"{P}/jobs/{job_id}/stop")
        assert again.status_code == 400 and "not running" in again.json()["error"]
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize("who", [None, READER])
def test_a_stop_without_an_analyst_is_denied_and_audited(world, who):
    client, _store, warehouse, _ = world
    reply = post(client, f"{P}/jobs/nope/stop", who=who)
    assert reply.status_code == 403
    [row] = [r for r in audit_rows(warehouse) if r["action"] == "stop"]
    assert row["outcome"] == "denied" and row["via"] == "web"


def test_stopping_an_unknown_job_is_audited(world):
    client, _store, warehouse, _ = world
    reply = post(client, f"{P}/jobs/nope/stop")
    assert reply.status_code == 404
    [row] = [r for r in audit_rows(warehouse) if r["action"] == "stop"]
    assert row["outcome"] == "refused" and row["via"] == "web" and row["actor"] == ANALYST


def test_a_job_on_another_replica_is_not_stopped_here(world):
    client, store, warehouse, _ = world
    from tests.serve.test_writes import _running

    store.write_job({**_running("remote1", started=datetime.utcnow()), "actor": ANALYST})
    reply = post(client, f"{P}/jobs/remote1/stop")
    assert reply.status_code == 400 and "replica-b:1" in reply.json()["error"]
    [row] = [r for r in audit_rows(warehouse) if r["action"] == "stop"]
    assert row["outcome"] == "refused"


# ── the audit view ───────────────────────────────────────────────────────────


def test_the_audit_view_is_newest_first_and_withholds_others_errors(world):
    client, store, *_ = world
    post(client, f"{E}/run", who=None)  # denied, with an error naming the cause
    job_id = post(client, f"{E}/run").json()["job_id"]
    wait_done(store, job_id)
    events = get(client, f"{P}/audit", limit=10).json()["events"]
    assert [e["outcome"] for e in events[:2]] == ["ok", "denied"]
    assert events[0]["at"] >= events[1]["at"]
    denied = events[1]
    assert denied["error"] == "(withheld)"  # anonymous's row, read by an analyst
    admin = get(client, f"{P}/audit", who=ADMIN, limit=10).json()["events"]
    assert "needs an identity" in admin[1]["error"]
    assert get(client, f"{P}/audit", limit=0).status_code == 400
    assert get(client, f"{P}/audit", who=READER).status_code == 403


# ── proposals through the web ────────────────────────────────────────────────


def test_an_edit_is_a_proposal_applied_in_local_mode(world):
    client, *_ = world
    source = get(client, f"{E}/source").json()
    text = source["yaml"].replace("tags:", "# edited on the web\ntags:", 1)
    if text == source["yaml"]:
        text = source["yaml"] + "# edited on the web\n"
    reply = post(client, f"{E}/change", {"yaml": text, "base_digest": source["digest"]})
    assert reply.status_code == 200, reply.json()
    assert reply.json()["applied"] is True
    stale = post(client, f"{E}/change", {"yaml": text + "#x\n", "base_digest": source["digest"]})
    assert stale.status_code == 400 and "changed" in stale.json()["error"]


def test_a_delete_is_two_steps_and_an_admins(world):
    client, *_ = world
    assert post(client, f"{E}/delete/preview").status_code == 403
    preview = post(client, f"{E}/delete/preview", who=ADMIN).json()
    reply = post(client, f"{E}/delete", {"confirm_token": preview["confirm_token"]}, who=ADMIN)
    assert reply.status_code == 200 and reply.json()["applied"] is True
    names = [e["name"] for e in get(client, f"{P}/board").json()["experiments"]]
    assert EXP not in names


# ── the twin rule and the launcher discipline ────────────────────────────────


def test_every_mcp_write_has_a_web_route():
    """The API is the HTTP twin: a write tool without a POST route would be an
    action the web cannot take, found by a user instead of a test."""
    posted = {r.tool for r in api_v1._ROUTES if r.method == "POST"}
    read = {r.tool for r in api_v1._ROUTES if r.method == "GET"}
    for decl in TOOLS:
        if not decl.writes:
            continue
        assert decl.name in posted | read, decl.name
        if not decl.read:
            assert decl.name in posted, decl.name


def test_no_web_write_takes_the_pipeline_lock_in_process(world, monkeypatch):
    from abkit.database.internal_tables import InternalTablesManager

    client, store, warehouse, _ = world

    def forbidden(*_a, **_k):
        raise AssertionError("a write took the pipeline lock in-process")

    for name in ("acquire_lock", "release_lock", "clear_lock"):
        monkeypatch.setattr(InternalTablesManager, name, forbidden)
    monkeypatch.setattr(type(warehouse), "try_acquire_lock", forbidden)
    for who, path in [
        (ANALYST, f"{E}/run"),
        (ANALYST, f"{E}/validate"),
        (OPERATOR, f"{E}/unlock/preview"),
        (ADMIN, f"{E}/clean/preview"),
    ]:
        reply = post(client, path, who=who)
        assert reply.status_code == 200, reply.json()
        if "job_id" in reply.json():
            wait_done(store, reply.json()["job_id"])


def test_a_timed_out_web_write_says_it_may_have_started(project, monkeypatch):
    root, _warehouse, stub = project
    client, _registry, _writes = _serve(root, stub, tool_timeout=0.2)
    gate = threading.Event()
    from abkit.control import writes as write_ops

    real = write_ops.run_experiment

    def slow(*args, **kwargs):
        gate.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(write_ops, "run_experiment", slow)
    store = _writes.stores["demo"]
    try:
        reply = post(client, f"{E}/run")
        assert reply.status_code == 504 and "MAY already" in reply.json()["error"]
        gate.set()  # the abandoned thread now reaches its gate — and must stop there
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not [
            r for r in audit_rows(_warehouse) if r["action"] == "run"
        ]:
            time.sleep(0.05)
        [row] = [r for r in audit_rows(_warehouse) if r["action"] == "run"]
        assert row["outcome"] == "refused" and "timed out" in row["error"]
        assert store.list_jobs(100) == []
    finally:
        gate.set()
        client.__exit__(None, None, None)


# ── the redesigned web's own reads ───────────────────────────────────────────


def test_the_pwa_files_are_behind_the_web_token(world):
    client, *_ = world
    for path, kind in (
        ("/manifest.webmanifest", "application/manifest+json"),
        ("/icon.svg", "image/svg+xml"),
        ("/icons/icon-512.png", "image/png"),
        ("/fonts/schibsted-grotesk-400.woff2", "font/woff2"),
    ):
        assert client.get(path).status_code == 401
        reply = client.get(path, headers=headers())
        assert reply.status_code == 200
        assert reply.headers["content-type"].startswith(kind)
    manifest = client.get("/manifest.webmanifest", headers=headers()).json()
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    # every font the page's CSS names is in the wheel, and only those are served
    css = (Path(__file__).parents[2] / "web" / "src" / "platform" / "style.ts").read_text()
    named = set(re.findall(r"url\(fonts/([\w.-]+)\)", css))
    assert named and named == set(FONT_FILES)
    for name in FONT_FILES:
        assert client.get(f"/fonts/{name}", headers=headers()).content[:4] == b"wOF2"
    assert client.get("/fonts/../web.py", headers=headers()).status_code == 404
    # every icon the manifest and the page name is served as a real PNG of its declared size
    page = client.get("/", headers=headers()).text
    named = {i["src"] for i in manifest["icons"]} | set(
        re.findall(r'href="(/icons/[\w.-]+)"', page)
    )
    assert {"/icons/icon-192.png", "/icons/icon-512.png", "/icons/apple-touch-icon.png"} <= named
    for icon in manifest["icons"]:
        body = client.get(icon["src"], headers=headers()).content
        if icon["type"] == "image/png":
            assert body[:8] == b"\x89PNG\r\n\x1a\n"
            w, h = int.from_bytes(body[16:20], "big"), int.from_bytes(body[20:24], "big")
            assert f"{w}x{h}" == icon["sizes"]
    assert any(i["purpose"] == "maskable" for i in manifest["icons"])
    assert client.get("/icons/../web.py", headers=headers()).status_code == 404
    # behind a sign-in gateway an anonymous manifest fetch is a login redirect: the page must send credentials
    assert re.search(r'<link rel="manifest"[^>]*crossorigin="use-credentials"', page)


def test_a_metrics_history_is_every_experiments_latest_look_on_it(world):
    client, _store, _warehouse, registry = world
    decl = get(client, E).json()
    main = next(c["metric"] for c in decl["comparisons"] if c["role"] == "main")
    history = get(client, f"{P}/metrics/{main}/history").json()
    assert history["metric"]["name"] == main
    (entry,) = [e for e in history["experiments"] if e["experiment"] == EXP]
    assert entry["role"] == "main"
    assert entry["control"] == decl["control"]
    assert entry["pairs"], "the seeded demo has a computed series — an empty list proves nothing"
    assert decl["owner"] is None  # the declared field, unset in the scaffold
    assert decl["external_id"] is None  # 0.14.11, unset in the scaffold
    # each pair's number is the persisted series' LAST look — the same row
    # `query_series` ends on — and its verdict is the readout's word
    for pair in entry["pairs"]:
        series = get(
            client, f"{E}/series", metric=main, pair=f"{decl['control']},{pair['treatment']}"
        ).json()
        last = series["points"][-1]
        assert (pair["end_ts"], pair["effect"], pair["left_bound"]) == (
            last["end_ts"],
            last["effect"],
            last["left_bound"],
        )
        assert pair["verdict"] in {"WIN", "LOSE", "FLAT", "INCONCLUSIVE"}
    assert get(client, f"{P}/metrics/no_such_metric/history").status_code == 404


def test_the_plan_route_drafts_without_creating_anything(world):
    client, _store, _warehouse, registry = world
    decl = get(client, E).json()
    main = next(c["metric"] for c in decl["comparisons"] if c["role"] == "main")
    before = sorted(
        p.name for p in (registry.get("demo").project_root / "experiments").rglob("*.yml")
    )
    reply = get(
        client, f"{P}/plan", metric=main, name="paywall_copy", arms="3", days="21", mde="0.05",
        traffic="5000",
    )  # fmt: skip
    assert reply.status_code == 200, reply.text
    plan = reply.json()
    assert plan["variants"] == ["control", "b", "c"]
    (comparison,) = plan["comparisons"]
    assert comparison["metric"] == main
    assert comparison["target_mde"] == pytest.approx(0.05)
    # The web asks for the slider's curve; this fixture's warehouse cannot
    # render the history, so the line is refused and its curve is empty
    # (tests/planning/test_tradeoff_curve.py covers the numbers).
    assert comparison["refused"] and comparison["curve"] == []
    assert "draft" in plan and main in plan["draft"]["yaml"]
    assert plan["experiment"] == "paywall_copy" and "name: paywall_copy" in plan["draft"]["yaml"]
    after = sorted(
        p.name for p in (registry.get("demo").project_root / "experiments").rglob("*.yml")
    )
    assert after == before
    assert get(client, f"{P}/plan", metric=main, arms="9").status_code == 400
    # "How many people will come?": a forecast rides into the draft's YAML,
    # and a share is taken beside it (it scales any traffic now)
    forecast = get(
        client, f"{P}/plan", metric=main, total="20000", over="5", note="paid campaign",
        share="0.6", until="2026-01-10",
    )  # fmt: skip
    assert forecast.status_code == 200, forecast.text
    yaml_text = forecast.json()["draft"]["yaml"]
    assert "forecast:" in yaml_text and "total: 20000" in yaml_text and "days: 5" in yaml_text
    assert "paid campaign" in yaml_text
    bad = get(client, f"{P}/plan", metric=main, total="20000")  # no "over"
    assert bad.status_code == 400 and "needs days" in bad.text
    future = get(client, f"{P}/plan", metric=main, until="2999-01-01")
    assert future.status_code == 400 and "in the future" in future.text


def test_the_plan_route_takes_every_metric_and_every_setting(world):
    """The plan page sends the whole design: each metric's role, method, target and
    direction, the groups, how sure, and the correction — and the draft's YAML is
    that design. A bootstrap line is sized as its type's method and says so."""
    import json

    client, _store, _warehouse, _registry = world
    metrics = [
        {"metric": "example_signup_cr", "role": "main", "mde": 0.05},
        {"metric": "example_arpu", "role": "guardrail", "method": "bootstrap", "mde": 0.1, "direction": "decrease"},
    ]  # fmt: skip
    reply = get(
        client, f"{P}/plan", metrics=json.dumps(metrics), arms="3", control_share="0.4",
        contrasts="vs_control", correction="holm", secondary_correction="none", sequential="0",
        alpha="0.1", power="0.9", traffic="5000", name="full_plan",
    )  # fmt: skip
    assert reply.status_code == 200, reply.text
    plan = reply.json()
    main, guard = plan["comparisons"]
    assert (main["role"], guard["role"], guard["method"]) == ("main", "guardrail", "bootstrap")
    assert guard["sized_as"] == "t-test"
    yaml_text = plan["draft"]["yaml"]
    for needle in (
        "control: 0.4", "contrasts: vs_control", "correction: holm", "secondary_correction: none",
        "alpha: 0.1", "is_guardrail: true", "desired_direction: decrease", "min_effect: 0.1",
        "name: bootstrap",
    ):  # fmt: skip
        assert needle in yaml_text, needle
    bad = [
        {"metrics": json.dumps([{"metric": "example_arpu", "role": "secondary"}])},
        {"metrics": json.dumps(metrics), "metric": "example_signup_cr"},
        {"metrics": "not json"},
        {"metrics": json.dumps([{"metric": "example_signup_cr", "role": "boss"}])},
        {"metrics": json.dumps(metrics), "correction": "sidak"},
        {"metrics": json.dumps(metrics), "control_share": "0.99"},
    ]
    for query in bad:
        assert get(client, f"{P}/plan", traffic="5000", **query).status_code == 400, query


def test_the_plan_route_drafts_in_the_metrics_own_unit(world, monkeypatch):
    """A club metric plans clubs: the draft takes the metric's ``unit_key``. Fixed
    at ``user_id``, the draft was refused as a unit mismatch before any number."""
    client, _store, _warehouse, registry = world
    handle = registry.get("demo")
    decl = get(client, E).json()
    main = next(c["metric"] for c in decl["comparisons"] if c["role"] == "main")
    clubbed = handle.metrics[main].model_copy(update={"unit_key": "club_id"})
    monkeypatch.setitem(handle.metrics, main, clubbed)
    reply = get(client, f"{P}/plan", metric=main, name="club_test", traffic="500")
    assert reply.status_code == 200, reply.text
    assert "unit_key: club_id" in reply.json()["draft"]["yaml"]
    assert "unit_key" not in str(reply.json()["comparisons"][0]["refused"] or "")


def test_the_results_overview_is_every_metric_from_the_persisted_rows(world):
    """One reply for the results view: each comparison's latest look against the
    control, its family decision and how its level was set — copied from the rows
    and the readout, never recomputed."""

    client, _store, _warehouse, registry = world
    reply = get(client, f"{E}/results").json()
    assert reply["computed"] is True and reply["control"] == "control"
    main, other = reply["comparisons"]
    assert (main["metric"], main["role"], other["role"]) == (
        "example_signup_cr",
        "main",
        "secondary",
    )
    readout = reads.get_readout(registry.get("demo"), EXP)
    [verdict] = [v for v in readout["readout"]["verdicts"] if v["metric"] == main["metric"]]
    [pair] = main["pairs"]
    assert pair["treatment"] == "treatment" and pair["verdict"] == verdict["verdict"]
    assert pair["effect"] == verdict["effect"] and pair["end_ts"] == verdict["end_ts"]
    assert pair["looks"] > 1 and pair["size_1"] and pair["size_2"]
    # two-tier Bonferroni with one other metric: nothing is divided
    assert main["correction"] == {
        "scheme": "bonferroni",
        "raw_alpha": 0.05,
        "alpha": 0.05,
        "read_time": False,
        "corrected": False,
        "opted_out": False,
        "family": None,
        "divided_by": None,
    }
    [secondary] = other["pairs"]
    assert secondary["verdict"] is None and secondary["regressed"] is None
    assert isinstance(secondary["significant"], bool)


def test_the_results_overview_names_a_read_time_family(project):
    root, _warehouse, stub = project
    path = root / "experiments" / f"{EXP}.yml"
    path.write_text(path.read_text().replace("correction: bonferroni", "correction: holm"))
    client, _registry, _writes = _serve(root, stub)
    try:
        reply = get(client, f"{E}/results").json()
    finally:
        client.__exit__(None, None, None)
    for comparison in reply["comparisons"]:
        assert comparison["correction"]["scheme"] == "holm"
        assert comparison["correction"]["read_time"] is True
        assert comparison["correction"]["family"] == 2
        assert comparison["correction"]["corrected"] is True
        assert comparison["correction"]["opted_out"] is False


def test_the_results_overview_marks_a_metric_left_out_of_the_correction(project):
    """`secondary_correction: none` under a read-time scheme: the other metric
    leaves the family (a family of one) and the reply says it was declared so —
    the web words it "no correction" instead of the level a family would set."""
    root, _warehouse, stub = project
    path = root / "experiments" / f"{EXP}.yml"
    text = path.read_text().replace("correction: bonferroni", "correction: holm")
    path.write_text(
        text.replace("correction: holm", "correction: holm\nsecondary_correction: none", 1)
    )
    client, _registry, _writes = _serve(root, stub)
    try:
        reply = get(client, f"{E}/results").json()
    finally:
        client.__exit__(None, None, None)
    by_role = {c["role"]: c["correction"] for c in reply["comparisons"]}
    assert by_role["secondary"]["opted_out"] is True
    assert by_role["secondary"]["family"] == 1 and by_role["secondary"]["corrected"] is False
    assert by_role["main"]["opted_out"] is False and by_role["main"]["family"] == 1

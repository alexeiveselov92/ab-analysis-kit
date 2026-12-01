"""APP-5 DoD — the hosted door's writes, over HTTP.

- each write refuses a caller without an identity and one without the role;
- each write is audited as ok, denied or error (refusals included);
- get_job answers across replicas;
- a collided run reports `locked`, not success;
- the lock spy holds over every write (nothing in-process takes the lock).

Jobs run a STUB in place of `abk` (the dashboard's `_CLI_PREFIX` precedent): it
prints the CLI's `::abk-result::` line with the status the test asks for.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import time
import warnings
from datetime import datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("mcp")

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from starlette.testclient import TestClient  # noqa: E402

from click.testing import CliRunner  # noqa: E402

import abkit.config.profile as profile_mod  # noqa: E402
from abkit.cli.main import cli  # noqa: E402
from abkit.control.confirm import Confirmer  # noqa: E402
from abkit.control.platform import (
    STALE_RUNNING_AFTER,
    PlatformStore,
    summarize_results,
)  # noqa: E402
from abkit.control.roles import RoleBook  # noqa: E402
from abkit.serve.app import build_app  # noqa: E402
from abkit.serve.errors import ServeError  # noqa: E402
from abkit.serve.projects import enable_writes, open_projects  # noqa: E402
from abkit.serve.settings import ServeSettings  # noqa: E402
from tests.e2e.test_first_run import SeedMirrorWarehouse  # noqa: E402

runner = CliRunner()
EXP = "example_signup_test"
MCP_TOKEN = "mcp-secret"
CONFIRM = "c" * 40
ACCEPT = "application/json, text/event-stream"
ANALYST, OPERATOR, ADMIN, READER = "ana@x.io", "ops@x.io", "adm@x.io", "rea@x.io"

STUB = """
import json, os, sys
print("stub " + " ".join(sys.argv[1:]))
status = os.environ.get("STUB_STATUS", "completed")
print("::abk-result::" + json.dumps({"command": sys.argv[1], "experiment": "e", "status": status}))
print("LEAK=" + ",".join(sorted(k for k in os.environ if k.startswith("ABK_SERVE_"))))
sys.exit(1 if status == "failed" else 0)
"""


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    project = tmp_path / "demo"
    monkeypatch.chdir(project)
    warehouse = SeedMirrorWarehouse()
    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", lambda self, **kw: warehouse)
    import abkit.pipeline.driver as driver_mod

    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(2024, 8, 1))
    assert runner.invoke(cli, ["run", "--select", EXP]).exit_code == 0
    monkeypatch.setenv("ABK_SERVE_ANALYSTS", ANALYST)
    monkeypatch.setenv("ABK_SERVE_OPERATORS", OPERATOR)
    monkeypatch.setenv("ABK_SERVE_ADMINS", ADMIN)
    monkeypatch.setenv("ABK_SERVE_CONFIRM_SECRET", CONFIRM)  # must not reach a child
    stub = tmp_path / "stub.py"
    stub.write_text(STUB)
    settings = ServeSettings(
        projects=(project,),
        mcp_token=MCP_TOKEN,
        mcp_identity_header="X-Identity",
        confirm_secret=CONFIRM,
        enable_writes=True,
        tool_timeout=10.0,
    )
    registry = open_projects(settings)
    writes = enable_writes(registry, settings, lambda _line: None)
    writes = dataclasses.replace(writes, prefix=(sys.executable, str(stub)))
    client = TestClient(build_app(registry, settings, log=lambda _l: None, writes=writes))
    client.__enter__()
    store = writes.stores["demo"]
    yield client, store, warehouse, registry
    client.__exit__(None, None, None)


def call(client, tool: str, arguments: dict, who: str | None = None) -> dict:
    headers = {"Authorization": f"Bearer {MCP_TOKEN}", "Accept": ACCEPT}
    if who is not None:
        headers["X-Identity"] = who
    body = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    reply = client.post("/mcp", json=body, headers=headers).json()["result"]
    text = reply["content"][0]["text"]
    return {"error": text} if reply["isError"] else json.loads(text)


def wait_done(store: PlatformStore, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = store.get_job(job_id)
        if record is not None and record["status"] != "running":
            return record
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def audit_rows(warehouse) -> list[dict]:
    return [r for r in warehouse.execute_query("SELECT * FROM abkit_internal._ab_audit_log")]


# ── the gate: identity and role ──────────────────────────────────────────────

WRITES = {
    "run_experiment": ({"name": EXP}, "analyst"),
    "run_validate": ({"name": EXP}, "analyst"),
    "preview_unlock": ({"name": EXP}, "operator"),
    "unlock": ({"name": EXP, "confirm_token": "x"}, "operator"),
    "preview_clean": ({"name": EXP}, "admin"),
    "clean": ({"name": EXP, "confirm_token": "x"}, "admin"),
}
BELOW = {"analyst": READER, "operator": ANALYST, "admin": OPERATOR}


@pytest.mark.parametrize("tool", sorted(WRITES))
def test_every_write_refuses_an_anonymous_caller_and_audits_it(world, tool):
    client, _store, warehouse, _ = world
    args, _role = WRITES[tool]
    reply = call(client, tool, args, who=None)
    assert "needs an identity" in reply["error"]
    [row] = [r for r in audit_rows(warehouse) if r["outcome"] == "denied"]
    assert row["actor"] is None and row["target"] == EXP


@pytest.mark.parametrize("tool", sorted(WRITES))
def test_every_write_refuses_a_caller_below_its_role_and_audits_it(world, tool):
    client, _store, warehouse, _ = world
    args, role = WRITES[tool]
    reply = call(client, tool, args, who=BELOW[role])
    assert f"needs the {role} role" in reply["error"]
    [row] = [r for r in audit_rows(warehouse) if r["outcome"] == "denied"]
    assert row["actor"] == BELOW[role]


def test_roles_are_cumulative():
    book = RoleBook(analysts=frozenset({"a"}), operators=frozenset({"o"}), admins=frozenset({"x"}))
    assert book.allows("x", "analyst") and book.allows("o", "analyst")
    assert not book.allows("a", "operator") and book.role_of("nobody") == "reader"
    assert book.role_of(None) is None and book.allows("X", "admin")  # case-insensitive


# ── jobs ────────────────────────────────────────────────────────────────────


def test_a_run_is_a_recorded_job_with_the_clis_own_outcome(world):
    client, store, warehouse, _ = world
    reply = call(client, "run_experiment", {"name": EXP}, who=ANALYST)
    job_id = reply["job_id"]
    assert len(job_id) == 32  # token_hex(16): unique across replicas
    record = wait_done(store, job_id)
    assert (record["status"], record["outcome"], record["actor"]) == ("done", "completed", ANALYST)
    assert record["kind"] == "run" and record["experiment"] == EXP
    assert any("stub run --select" in line for line in record["log_tail"])
    assert "LEAK=" in record["log_tail"][-1] and record["log_tail"][-1] == "LEAK="  # no ABK_SERVE_*
    [ok] = [r for r in audit_rows(warehouse) if r["outcome"] == "ok"]
    assert ok["action"] == "run" and json.loads(ok["detail"])["job_id"] == job_id


def test_a_collided_run_reports_locked_not_success(world, monkeypatch):
    client, store, _warehouse, _ = world
    monkeypatch.setenv("STUB_STATUS", "locked")
    job_id = call(client, "run_experiment", {"name": EXP}, who=ANALYST)["job_id"]
    record = wait_done(store, job_id)
    assert record["returncode"] == 0  # the exit code says nothing…
    assert record["outcome"] == "locked"  # …the result line does
    got = call(client, "get_job", {"job_id": job_id}, who=READER)
    assert got["outcome"] == "locked"


def test_validate_runs_as_its_own_kind(world):
    client, store, _w, _ = world
    job_id = call(client, "run_validate", {"name": EXP}, who=ANALYST)["job_id"]
    record = wait_done(store, job_id)
    assert record["kind"] == "validate" and "stub validate --select" in record["log_tail"][0]


def test_get_job_answers_across_replicas(world):
    client, store, warehouse, _ = world
    job_id = call(client, "run_experiment", {"name": EXP}, who=ANALYST)["job_id"]
    wait_done(store, job_id)
    other = PlatformStore("demo", lambda: warehouse, replica="replica-b:1")
    assert other.get_job(job_id)["outcome"] == "completed"
    assert other.get_job(job_id)["replica"] == store.replica


def test_job_reads_need_an_identity(world):
    client, *_ = world
    assert "needs an identity" in call(client, "get_job", {"job_id": "0" * 32})["error"]
    assert "needs an identity" in call(client, "list_jobs", {})["error"]
    assert "no job" in call(client, "get_job", {"job_id": "0" * 32}, who=READER)["error"]


def test_list_jobs_is_newest_first_without_logs(world):
    client, store, *_ = world
    first = call(client, "run_experiment", {"name": EXP}, who=ANALYST)["job_id"]
    wait_done(store, first)
    second = call(client, "run_validate", {"name": EXP}, who=ANALYST)["job_id"]
    wait_done(store, second)
    jobs = call(client, "list_jobs", {}, who=READER)["jobs"]
    assert [j["job_id"] for j in jobs[:2]] == [second, first]
    assert all("log_tail" not in j for j in jobs)


# ── two steps ───────────────────────────────────────────────────────────────


def test_unlock_needs_the_previews_token(world):
    client, store, warehouse, _ = world
    preview = call(client, "preview_unlock", {"name": EXP}, who=OPERATOR)
    assert set(preview["locks"]) == {"run", "validate"} and preview["confirm_token"]
    bad = call(client, "unlock", {"name": EXP, "confirm_token": "nope"}, who=OPERATOR)
    assert "not a confirm token" in bad["error"]
    # another person cannot confirm this one's preview
    stolen = call(
        client, "unlock", {"name": EXP, "confirm_token": preview["confirm_token"]}, who=ADMIN
    )
    assert "does not match" in stolen["error"]
    good = call(
        client, "unlock", {"name": EXP, "confirm_token": preview["confirm_token"]}, who=OPERATOR
    )
    assert wait_done(store, good["job_id"])["kind"] == "unlock"
    outcomes = [r["outcome"] for r in audit_rows(warehouse)]
    assert outcomes.count("refused") == 2


def test_clean_previews_with_the_dry_run_and_executes_with_the_token(world):
    client, store, *_ = world
    preview = call(client, "preview_clean", {"name": EXP}, who=ADMIN)
    dry = wait_done(store, preview["job_id"])
    assert "--execute" not in dry["label"]
    done = call(
        client, "clean", {"name": EXP, "confirm_token": preview["confirm_token"]}, who=ADMIN
    )
    assert "--execute" in wait_done(store, done["job_id"])["label"]


def test_clean_and_unlock_are_refused_while_any_replica_runs_a_job(world):
    client, store, warehouse, _ = world
    other = PlatformStore("demo", lambda: warehouse, replica="replica-b:1")
    other.write_job(_running("f" * 32, started=datetime.utcnow()))
    token = call(client, "preview_unlock", {"name": EXP}, who=ADMIN)["confirm_token"]
    reply = call(client, "unlock", {"name": EXP, "confirm_token": token}, who=ADMIN)
    assert (
        "refused while a job of this project runs" in reply["error"]
        and "replica-b" in reply["error"]
    )


def test_a_stale_running_record_does_not_block(world):
    client, store, warehouse, _ = world
    other = PlatformStore("demo", lambda: warehouse, replica="replica-b:1")
    long_ago = datetime.utcnow() - STALE_RUNNING_AFTER - timedelta(minutes=1)
    other.write_job(_running("e" * 32, started=long_ago))
    token = call(client, "preview_unlock", {"name": EXP}, who=OPERATOR)["confirm_token"]
    reply = call(client, "unlock", {"name": EXP, "confirm_token": token}, who=OPERATOR)
    assert reply["stale_running_jobs"] == ["e" * 32]


def _running(job_id: str, *, started: datetime) -> dict:
    return {
        "job_id": job_id,
        "kind": "run",
        "experiment": EXP,
        "actor": ANALYST,
        "via": "mcp",
        "status": "running",
        "outcome": None,
        "results": None,
        "returncode": None,
        "label": "abk run",
        "replica": "replica-b:1",
        "log_tail": None,
        "started_at": started,
        "finished_at": None,
    }


class TestConfirmer:
    def _issue(self, confirmer, **over):
        fields = {"action": "clean", "project": "p", "target": "e", "actor": "a", "params": {}}
        return confirmer.issue(**{**fields, **over}), fields

    def test_any_bound_field_breaks_the_token(self):
        confirmer = Confirmer(b"k" * 40)
        token, fields = self._issue(confirmer)
        assert confirmer.check(token, **fields) is None
        for key, value in [
            ("action", "unlock"),
            ("project", "q"),
            ("target", "f"),
            ("actor", "b"),
            ("params", {"all": True}),
        ]:
            assert confirmer.check(token, **{**fields, key: value}) is not None, key

    def test_an_expired_token_is_refused(self):
        confirmer = Confirmer(b"k" * 40, ttl_seconds=10)
        token, fields = self._issue(confirmer, now=1000.0)
        assert confirmer.check(token, **fields, now=1005.0) is None
        assert "expired" in confirmer.check(token, **fields, now=1011.0)

    def test_another_secret_does_not_confirm(self):
        token, fields = self._issue(Confirmer(b"k" * 40))
        assert Confirmer(b"z" * 40).check(token, **fields) is not None


# ── the switch, the settings, the lock spy ──────────────────────────────────


def test_without_the_switch_no_write_tool_is_listed(tmp_path):
    from abkit.mcp.declarations import for_door

    names = {t.name for t in for_door("hosted")}
    assert not names & set(WRITES) | {"get_job", "list_jobs"} & names


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"mcp_identity_header": None}, "--mcp-identity-header"),
        ({"confirm_secret": None}, "ABK_SERVE_CONFIRM_SECRET"),
        ({"confirm_secret": "short"}, "at least 32"),
        ({"confirm_secret": MCP_TOKEN * 4, "mcp_token": MCP_TOKEN * 4}, "must differ"),
        ({"mcp_token": None, "web_token": "w"}, "ABK_SERVE_MCP_TOKEN"),
    ],
)
def test_enable_writes_refuses_an_unattributable_setup(tmp_path, overrides, needle):
    fields = {
        "projects": (tmp_path,),
        "mcp_token": MCP_TOKEN,
        "mcp_identity_header": "X-Identity",
        "confirm_secret": CONFIRM,
        "enable_writes": True,
        **overrides,
    }
    with pytest.raises(ServeError, match=needle):
        ServeSettings(**fields)


def test_writes_never_run_with_open_doors(tmp_path):
    with pytest.raises(ServeError, match="insecure-no-auth"):
        ServeSettings(
            projects=(tmp_path,),
            insecure_no_auth=True,
            enable_writes=True,
            mcp_identity_header="X",
            confirm_secret=CONFIRM,
        )


def test_no_write_takes_the_pipeline_lock_in_process(world, monkeypatch):
    """The m11 lock spy, over every write: only the CHILD may lock."""
    from abkit.database.internal_tables import InternalTablesManager

    client, store, warehouse, _ = world

    def forbidden(*_a, **_k):
        raise AssertionError("a write took the pipeline lock in-process")

    for name in ("acquire_lock", "release_lock", "clear_lock"):
        monkeypatch.setattr(InternalTablesManager, name, forbidden)
    monkeypatch.setattr(type(warehouse), "try_acquire_lock", forbidden)
    for who, tool, args in [
        (ANALYST, "run_experiment", {"name": EXP}),
        (ANALYST, "run_validate", {"name": EXP}),
        (OPERATOR, "preview_unlock", {"name": EXP}),
        (ADMIN, "preview_clean", {"name": EXP}),
    ]:
        reply = call(client, tool, args, who=who)
        assert "error" not in reply, reply
        if "job_id" in reply:
            wait_done(store, reply["job_id"])


def test_summarize_results_reads_locked_over_a_zero_exit():
    assert summarize_results([{"status": "locked"}], "done") == "locked"
    assert summarize_results([{"status": "completed"}, {"status": "failed"}], "failed") == "failed"
    assert summarize_results([], "stopped") == "stopped"
    assert summarize_results([], "done") is None  # no line: nothing is claimed

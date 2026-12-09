"""APP-6 — config proposals (local mode) and the checkout refresh, over HTTP.

- a change needs the digest it was written against, validates at both levels,
  archives the old file and lands in the served selection at once;
- a plan_draft's YAML is refused until its assignment is supplied;
- a delete is two-step, bound to the file as previewed, once;
- every attempt is ONE audit row, under the proposal's own action name;
- ``refresh_project`` fast-forwards a real git checkout and reloads it, and
  refuses (keeping the old config) what it must not do;
- nothing here takes the pipeline lock in-process.
"""

from __future__ import annotations

import dataclasses
import shutil
import subprocess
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

import abkit.config.profile as profile_mod  # noqa: E402
from abkit.cli.main import cli  # noqa: E402
from abkit.control import checkout  # noqa: E402
from abkit.control.checkout import CheckoutRefresher, parse_interval_seconds  # noqa: E402
from abkit.serve.app import build_app  # noqa: E402
from abkit.serve.errors import ServeError  # noqa: E402
from abkit.serve.projects import build_refresher, enable_writes, open_projects  # noqa: E402
from abkit.serve.settings import ServeSettings  # noqa: E402
from tests.e2e.test_first_run import SeedMirrorWarehouse  # noqa: E402
from tests.serve.test_writes import (  # noqa: E402
    ADMIN,
    ANALYST,
    CONFIRM,
    EXP,
    MCP_TOKEN,
    OPERATOR,
    READER,
    STUB,
    audit_rows,
    call,
    runner,
    wait_done,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

ADMIN2 = "adm2@x.io"
GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@x.io", "-c", "commit.gpgsign=false"]


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *GIT_ID, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _settings(project: Path, **overrides) -> ServeSettings:
    fields = {
        "projects": (project,),
        "mcp_token": MCP_TOKEN,
        "mcp_identity_header": "X-Identity",
        "confirm_secret": CONFIRM,
        "enable_writes": True,
        "config_writes": "local",
        "tool_timeout": 20.0,
    } | overrides
    return ServeSettings(**fields)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A served checkout of a git repository, with an author's clone beside it.

    ``origin.git`` is the upstream; ``served/`` is what abk serve reads;
    ``author/`` is where "someone else" commits and pushes (a merged proposal).
    """
    seed = tmp_path / "seed"
    seed.mkdir()
    monkeypatch.chdir(seed)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    git(seed / "demo", "init", "-q", "-b", "main")
    git(seed / "demo", "add", "-A")
    git(seed / "demo", "commit", "-q", "-m", "seed")
    git(tmp_path, "clone", "-q", "--bare", str(seed / "demo"), "origin.git")
    git(tmp_path, "clone", "-q", "origin.git", "served")
    git(tmp_path, "clone", "-q", "origin.git", "author")
    project = tmp_path / "served"
    monkeypatch.chdir(project)
    warehouse = SeedMirrorWarehouse()
    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", lambda self, **kw: warehouse)
    import abkit.pipeline.driver as driver_mod

    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(2024, 8, 1))
    monkeypatch.setenv("ABK_SERVE_ANALYSTS", ANALYST)
    monkeypatch.setenv("ABK_SERVE_OPERATORS", OPERATOR)
    monkeypatch.setenv("ABK_SERVE_ADMINS", f"{ADMIN} {ADMIN2}")
    stub = tmp_path / "stub.py"
    stub.write_text(STUB)
    settings = _settings(project)
    registry = open_projects(settings)
    logged: list[str] = []
    refresher = build_refresher(registry, settings, logged.append)
    writes = enable_writes(registry, settings, logged.append, refresher=refresher)
    writes = dataclasses.replace(writes, prefix=(sys.executable, str(stub)))
    client = TestClient(
        build_app(registry, settings, log=lambda _l: None, writes=writes, refresher=refresher)
    )
    client.__enter__()
    world = dataclasses.make_dataclass(
        "World",
        [
            "client",
            "store",
            "warehouse",
            "registry",
            "project",
            "author",
            "refresher",
            "logged",
            "writes",
        ],
    )(
        client,
        writes.stores["demo"],
        warehouse,
        registry,
        project,
        tmp_path / "author",
        refresher,
        logged,
        writes,
    )
    yield world
    client.__exit__(None, None, None)


def source(world, who: str = ANALYST) -> dict:
    reply = call(world.client, "get_experiment_source", {"name": EXP}, who=who)
    assert "error" not in reply, reply
    return reply


def proposal_rows(world, action: str) -> list[dict]:
    return [r for r in audit_rows(world.warehouse) if r["action"] == action]


EXP_FILE = Path("experiments") / f"{EXP}.yml"


# ── reading the source ──────────────────────────────────────────────────────


def test_the_source_is_the_file_and_its_digest(world):
    from abkit.tuning.config_files import text_digest

    reply = source(world)
    on_disk = (world.project / EXP_FILE).read_text()
    assert reply["yaml"] == on_disk and reply["digest"] == text_digest(on_disk)
    assert reply["path"] == EXP_FILE.as_posix() and reply["mode"] == "local"


@pytest.mark.parametrize("who", [None, READER])
def test_the_source_needs_an_analyst(world, who):
    reply = call(world.client, "get_experiment_source", {"name": EXP}, who=who)
    assert "error" in reply and ("identity" in reply["error"] or "analyst" in reply["error"])


def test_local_mode_has_no_pending_proposals(world):
    reply = call(world.client, "list_proposals", {}, who=ANALYST)
    assert reply["proposals"] == [] and reply["mode"] == "local" and "audit" in reply["note"]


# ── changing an experiment ──────────────────────────────────────────────────


def _bump_alpha(text: str) -> str:
    assert "alpha: 0.05\n" in text
    return text.replace("alpha: 0.05\n", "alpha: 0.01\n")


def test_a_change_lands_archived_audited_and_served(world):
    before = source(world)
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": _bump_alpha(before["yaml"]), "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert reply["applied"] is True and reply["mode"] == "local", reply
    assert "alpha: 0.01" in (world.project / EXP_FILE).read_text()
    archived = world.project / reply["archived"]
    assert archived.read_text() == before["yaml"]  # the old bytes, verbatim
    served = call(world.client, "get_experiment", {"name": EXP}, who=ANALYST)
    assert served["alpha"] == 0.01  # re-resolved: the selection serves the new text
    [row] = proposal_rows(world, "propose_experiment_change")
    assert row["outcome"] == "ok" and row["actor"] == ANALYST and row["target"] == EXP
    assert '"mode": "local"' in row["detail"] and reply["digest"] in row["detail"]
    assert not [r for r in audit_rows(world.warehouse) if r["action"] == "save"]  # ONE row


@pytest.mark.parametrize(
    ("digest", "needle"),
    [("", "base_digest' is required"), ("0" * 64, "changed in the project directory")],
)
def test_a_change_needs_the_digest_it_was_written_against(world, digest, needle):
    before = source(world)
    args = {"name": EXP, "yaml": _bump_alpha(before["yaml"]), "base_digest": digest}
    reply = call(world.client, "propose_experiment_change", args, who=ANALYST)
    assert needle in reply["error"]
    assert (world.project / EXP_FILE).read_text() == before["yaml"]
    [row] = proposal_rows(world, "propose_experiment_change")
    assert row["outcome"] == "refused"


def test_a_change_is_validated_at_level_two_and_never_forced(world):
    before = source(world)
    broken = before["yaml"].replace("metric: example_arpu", "metric: no_such_metric")
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": broken, "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert "not valid for this project" in reply["error"]
    assert "save it anyway" not in reply["error"]  # the dashboard's hint: no such action here
    assert (world.project / EXP_FILE).read_text() == before["yaml"]


def test_a_create_is_validated_at_level_two_and_never_forced(world):
    text = source(world)["yaml"].replace(f"name: {EXP}", "name: other_one")
    broken = text.replace("metric: example_arpu", "metric: no_such_metric")
    reply = call(world.client, "propose_experiment_create", {"yaml": broken}, who=ANALYST)
    assert "not valid for this project" in reply["error"]
    assert not (world.project / "experiments" / "other_one.yml").exists()


def test_a_template_cannot_reach_the_interpreter(world, tmp_path):
    marker = tmp_path / "pwned"
    before = source(world)
    evil = before["yaml"].replace(
        "  query_file: sql/example_assignment.sql",
        "  query: \"{{ cycler.__init__.__globals__.os.system('touch " + str(marker) + "') }}\"",
    )
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": evil, "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert "error" in reply and "unsafe" in reply["error"]
    assert not marker.exists()


def test_a_template_cannot_spend_the_servers_cpu(world, monkeypatch):
    """The sandbox limits what a template REACHES; the bounded child limits
    what it COSTS. A proposal whose assignment SQL is a CPU bomb is refused at
    the bound, the server keeps answering, and the file is untouched."""
    import abkit.loaders.query_template as qt

    monkeypatch.setattr(qt, "DEFAULT_RENDER_BOUNDS", qt.RenderBounds(cpu_seconds=1))
    before = source(world)
    bomb = (
        "{% for i in range(100000) %}{% for j in range(100000) %}{% endfor %}{% endfor %}"
        "SELECT user_id, variant, exposure_ts FROM t"
    )
    evil = before["yaml"].replace("  query_file: sql/example_assignment.sql", f'  query: "{bomb}"')
    started = time.monotonic()
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": evil, "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert "error" in reply and "exceeded its bounds" in reply["error"]
    assert time.monotonic() - started < 15
    assert source(world)["digest"] == before["digest"]


@pytest.mark.parametrize("query_file", ["/etc/hostname", "../outside.sql", "sql/nope.sql"])
def test_the_yamls_own_query_file_stays_inside_the_project(world, query_file):
    before = source(world)
    text = before["yaml"].replace(
        "query_file: sql/example_assignment.sql", f"query_file: {query_file}"
    )
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": text, "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert "assignment.query_file" in reply["error"]
    assert str(world.project) not in reply["error"]


def test_a_refusal_never_names_a_server_path(world):
    text = source(world)["yaml"].replace(f"name: {EXP}", "name: other_one")
    text = text.replace("metric: example_arpu", "metric: no_such_metric")
    (world.project / "experiments" / "other_one.yml").write_text("name: [broken\n")
    reply = call(world.client, "propose_experiment_create", {"yaml": text}, who=ANALYST)
    assert "error" in reply and str(world.project) not in reply["error"]


def test_yaml_aliases_are_refused(world):
    before = source(world)
    text = before["yaml"].replace("tags: [example]", "tags: &t [example]\ndescription2: *t")
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": text, "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert "anchors and aliases" in reply["error"]


def test_a_rename_needs_the_admin_role(world):
    before = source(world)
    renamed = before["yaml"].replace(f"name: {EXP}", "name: renamed_one")
    args = {"name": EXP, "yaml": renamed, "base_digest": before["digest"]}
    reply = call(world.client, "propose_experiment_change", args, who=ANALYST)
    assert "needs the admin role" in reply["error"]
    assert (world.project / EXP_FILE).read_text() == before["yaml"]
    reply = call(world.client, "propose_experiment_change", args, who=ADMIN)
    assert reply.get("applied") is True and reply["renamed_from"] == EXP, reply


def test_an_identical_change_is_refused(world):
    before = source(world)
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": before["yaml"], "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert "identical" in reply["error"]


def test_a_change_is_refused_while_a_job_runs_on_the_experiment(world, monkeypatch):
    monkeypatch.setenv("STUB_SLEEP", "3")
    job = call(world.client, "run_experiment", {"name": EXP}, who=ANALYST)
    before = source(world)
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": _bump_alpha(before["yaml"]), "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert "running 'run' job" in reply["error"]
    wait_done(world.store, job["job_id"])
    assert (world.project / EXP_FILE).read_text() == before["yaml"]


PROPOSAL_ROLES = {
    "get_experiment_source": ({"name": EXP}, "analyst"),
    "list_proposals": ({}, "analyst"),
    "propose_experiment_change": ({"name": EXP, "yaml": "x: 1\n", "base_digest": "d"}, "analyst"),
    "propose_experiment_create": ({"yaml": "x: 1\n"}, "analyst"),
    "preview_delete_experiment": ({"name": EXP}, "admin"),
    "propose_experiment_delete": ({"name": EXP, "confirm_token": "x"}, "admin"),
    "refresh_project": ({}, "analyst"),
}
BELOW = {"analyst": READER, "operator": ANALYST, "admin": OPERATOR}


def test_every_new_tools_role_is_the_declared_one(world):
    from abkit.mcp.declarations import BY_NAME

    assert set(PROPOSAL_ROLES) == {
        t.name for t in BY_NAME.values() if t.proposals or t.name == "refresh_project"
    }
    for tool, (args, role) in PROPOSAL_ROLES.items():
        assert BY_NAME[tool].role == role, tool
        reply = call(world.client, tool, args, who=BELOW[role])
        assert f"the {role} role" in reply.get("error", ""), (tool, reply)
        if role != "analyst":
            reply = call(world.client, tool, args, who=ANALYST)
            assert f"the {role} role" in reply.get("error", ""), (tool, reply)


def test_a_reader_cannot_propose_and_is_audited(world):
    before = source(world)
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": _bump_alpha(before["yaml"]), "base_digest": before["digest"]},
        who=READER,
    )
    assert "needs the analyst role" in reply["error"]
    [row] = proposal_rows(world, "propose_experiment_change")
    assert row["outcome"] == "denied"


# ── creating one from a draft ───────────────────────────────────────────────

DRAFT = {
    "name": "checkout_flow",
    "variants": ["control", "treatment"],
    "start_ts": "2024-07-01",
    "duration_days": 14,
    "comparisons": [{"metric": "example_signup_cr", "is_main_metric": True}],
    "traffic_per_day": 1000,
}


def _draft_yaml(world) -> str:
    planned = call(
        world.client,
        "plan_draft",
        {"draft": DRAFT, "baselines": {"example_signup_cr": {"prop": 0.1, "n": 10000}}},
        who=ANALYST,
    )
    assert "error" not in planned, planned
    return planned["draft"]["yaml"]


def test_a_draft_is_refused_until_its_assignment_is_supplied(world):
    reply = call(
        world.client, "propose_experiment_create", {"yaml": _draft_yaml(world)}, who=ANALYST
    )
    assert "still the draft placeholder" in reply["error"]
    assert not (world.project / "experiments" / "checkout_flow.yml").exists()


def test_a_draft_with_its_assignment_sql_becomes_an_experiment(world):
    sql = (world.project / "sql" / "example_assignment.sql").read_text()
    reply = call(
        world.client,
        "propose_experiment_create",
        {"yaml": _draft_yaml(world), "assignment_query": sql},
        who=ANALYST,
    )
    assert reply.get("applied") is True, reply
    assert "from a draft plan" in reply["summary"]
    written = (world.project / "experiments" / "checkout_flow.yml").read_text()
    assert "-- abkit draft" not in written and "query: |" in written  # a readable block
    listed = call(world.client, "list_experiments", {}, who=ANALYST)
    assert "checkout_flow" in {row["name"] for row in listed["experiments"]}
    [row] = proposal_rows(world, "propose_experiment_create")
    assert row["outcome"] == "ok" and row["target"] == "checkout_flow"
    assert not [r for r in audit_rows(world.warehouse) if r["action"] == "create"]  # ONE row


def test_a_draft_can_point_at_an_assignment_file_in_the_project(world):
    reply = call(
        world.client,
        "propose_experiment_create",
        {"yaml": _draft_yaml(world), "assignment_query_file": "sql/example_assignment.sql"},
        who=ANALYST,
    )
    assert reply.get("applied") is True, reply
    written = (world.project / "experiments" / "checkout_flow.yml").read_text()
    assert "query_file: sql/example_assignment.sql" in written and "query:" not in written


@pytest.mark.parametrize(
    ("extra", "needle"),
    [
        ({"assignment_query_file": "sql/nope.sql"}, "is not in the project directory"),
        ({"assignment_query_file": "../outside.sql"}, "inside the project"),
        ({"assignment_query_file": "/etc/passwd"}, "inside the project"),
        ({"assignment_query": "select 1", "assignment_query_file": "sql/x.sql"}, "not both"),
    ],
)
def test_a_draft_assignment_must_be_one_real_thing(world, extra, needle):
    reply = call(
        world.client,
        "propose_experiment_create",
        {"yaml": _draft_yaml(world), **extra},
        who=ANALYST,
    )
    assert needle in reply["error"]


def test_an_assignment_file_may_not_escape_through_a_symlink(world, tmp_path):
    outside = tmp_path / "outside.sql"
    outside.write_text("select 1")
    (world.project / "sql" / "escape.sql").symlink_to(outside)
    reply = call(
        world.client,
        "propose_experiment_create",
        {"yaml": _draft_yaml(world), "assignment_query_file": "sql/escape.sql"},
        who=ANALYST,
    )
    assert "is not in the project directory" in reply["error"]


def test_a_real_assignment_is_not_overridden(world):
    text = source(world)["yaml"].replace(f"name: {EXP}", "name: copy_of_it")
    reply = call(
        world.client,
        "propose_experiment_create",
        {"yaml": text, "assignment_query": "select 1"},
        who=ANALYST,
    )
    assert "already declares its assignment" in reply["error"]


def test_a_create_cannot_reuse_a_name(world):
    reply = call(
        world.client, "propose_experiment_create", {"yaml": source(world)["yaml"]}, who=ANALYST
    )
    assert "error" in reply and EXP in reply["error"]


# ── deleting one, in two steps ──────────────────────────────────────────────


def _preview(world, who: str = ADMIN) -> dict:
    reply = call(world.client, "preview_delete_experiment", {"name": EXP}, who=who)
    assert "error" not in reply, reply
    return reply


def test_a_delete_is_two_step_and_archives(world):
    preview = _preview(world)
    assert "persisted rows stay" in preview["note"]
    assert (world.project / EXP_FILE).exists()  # the preview changed nothing
    reply = call(
        world.client,
        "propose_experiment_delete",
        {"name": EXP, "confirm_token": preview["confirm_token"]},
        who=ADMIN,
    )
    assert reply.get("applied") is True, reply
    assert not (world.project / EXP_FILE).exists()
    assert (world.project / reply["archived"]).exists()
    [row] = [r for r in proposal_rows(world, "propose_experiment_delete") if r["outcome"] == "ok"]
    assert '"confirm"' in row["detail"]
    assert not [r for r in audit_rows(world.warehouse) if r["action"] == "delete"]  # ONE row


def test_a_delete_token_confirms_once(world):
    preview = _preview(world)
    args = {"name": EXP, "confirm_token": preview["confirm_token"]}
    assert call(world.client, "propose_experiment_delete", args, who=ADMIN).get("applied")
    # put the file back so only the token, not the missing file, can refuse
    git(world.project, "checkout", "--", EXP_FILE.as_posix())
    world.registry.get("demo").reload()
    reply = call(world.client, "propose_experiment_delete", args, who=ADMIN)
    assert "already used" in reply["error"]


def test_a_delete_token_is_the_previewers_own(world):
    preview = _preview(world)
    for who, needle in ((OPERATOR, "needs the admin role"), (ADMIN2, "does not match")):
        reply = call(
            world.client,
            "propose_experiment_delete",
            {"name": EXP, "confirm_token": preview["confirm_token"]},
            who=who,
        )
        assert needle in reply["error"], who
    reply = call(
        world.client,
        "propose_experiment_delete",
        {"name": EXP, "confirm_token": "abkc2.1.2.3.4"},
        who=ADMIN,
    )
    assert "does not match" in reply["error"]
    assert (world.project / EXP_FILE).exists()


def test_a_file_changed_after_the_preview_is_not_deleted(world):
    preview = _preview(world)
    path = world.project / EXP_FILE
    path.write_text(path.read_text() + "# edited after the preview\n")
    reply = call(
        world.client,
        "propose_experiment_delete",
        {"name": EXP, "confirm_token": preview["confirm_token"]},
        who=ADMIN,
    )
    assert (
        "changed since the preview" in reply["error"]
        and "preview_delete_experiment" in reply["error"]
    )
    assert path.exists()


def test_only_an_admin_previews_a_delete(world):
    reply = call(world.client, "preview_delete_experiment", {"name": EXP}, who=OPERATOR)
    assert "needs the admin role" in reply["error"]


# ── the refresh ─────────────────────────────────────────────────────────────


def _push_change(world, old: str, new: str) -> str:
    path = world.author / EXP_FILE
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    git(world.author, "commit", "-q", "-am", "merged proposal")
    git(world.author, "push", "-q")
    return git(world.author, "rev-parse", "HEAD")


def test_refresh_fast_forwards_and_serves_the_merged_config(world):
    head = _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    before = call(world.client, "get_experiment", {"name": EXP}, who=ANALYST)
    assert before["alpha"] == 0.05
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert reply["moved"] is True and reply["after"] == head, reply
    after = call(world.client, "get_experiment", {"name": EXP}, who=ANALYST)
    assert after["alpha"] == 0.02
    [row] = proposal_rows(world, "refresh_project")
    assert row["outcome"] == "ok" and head in row["detail"]
    assert any("refreshed" in line for line in world.logged)
    # the requester's move is its own refresh_project row, by the person —
    # not a second, anonymous checkout_moved row
    assert not [r for r in audit_rows(world.warehouse) if r["action"] == "checkout_moved"]


def test_refresh_with_nothing_new_reports_it(world):
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert reply["moved"] is False and reply["before"] == reply["after"]


def test_a_diverged_checkout_is_reported_never_reset(world):
    """A local commit on a DIFFERENT line: a plain merge would succeed with a
    merge commit, so only --ff-only refuses it."""
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    readme = world.project / "README.md"
    readme.write_text(readme.read_text() + "\nlocal note\n")
    git(world.project, "commit", "-q", "-am", "a local commit")
    head = git(world.project, "rev-parse", "HEAD")
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    # the local commit itself is re-read (it moved HEAD outside a refresh)
    assert "nothing was merged" in reply["error"] and "re-read" in reply["error"]
    assert git(world.project, "rev-parse", "HEAD") == head  # nothing merged, nothing reset
    [row] = proposal_rows(world, "refresh_project")
    assert row["outcome"] == "refused"


def test_a_local_edit_the_merge_would_clobber_blocks_the_refresh(world):
    """A local-mode proposal leaves the checkout dirty; git refuses to overwrite it."""
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    before = source(world)
    call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": _bump_alpha(before["yaml"]), "base_digest": before["digest"]},
        who=ANALYST,
    )
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert "previous config stays served" in reply["error"]
    assert "alpha: 0.01" in (world.project / EXP_FILE).read_text()  # the local edit survives


def test_refresh_is_refused_while_a_job_reads_the_checkout(world, monkeypatch):
    monkeypatch.setenv("STUB_SLEEP", "3")
    job = call(world.client, "run_experiment", {"name": EXP}, who=ANALYST)
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert "while a job reads it" in reply["error"]
    wait_done(world.store, job["job_id"])


def test_refresh_needs_an_analyst(world):
    reply = call(world.client, "refresh_project", {}, who=READER)
    assert "needs the analyst role" in reply["error"]


def test_the_loop_pass_logs_failures_and_never_raises(world):
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    git(world.project, "remote", "set-url", "origin", "https://user:s3cret@invalid.example/x.git")
    world.refresher.refresh_all()
    line = next(line for line in world.logged if "checkout refresh" in line)
    # git strips the userinfo itself here; _mask is the belt for outputs that do not
    assert "s3cret" not in line and "invalid.example" in line


def test_the_loop_pass_says_skipped_for_a_refusal(world, monkeypatch):
    monkeypatch.setenv("STUB_SLEEP", "3")
    job = call(world.client, "run_experiment", {"name": EXP}, who=ANALYST)
    world.refresher.refresh_all()
    line = next(line for line in world.logged if "checkout refresh" in line)
    assert "skipped" in line and "while a job reads it" in line
    wait_done(world.store, job["job_id"])


def test_the_loop_pass_moves_the_checkout(world):
    head = _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    world.refresher.refresh_all()
    assert git(world.project, "rev-parse", "HEAD") == head
    assert world.registry.get("demo").require_experiment(EXP)[1].alpha == 0.02


def test_a_project_outside_git_cannot_be_refreshed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "plain"]).exit_code == 0
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    registry = open_projects(_settings(tmp_path / "plain", enable_writes=False, config_writes=None))
    refresher = CheckoutRefresher(registry, lambda _l: None)
    from abkit.control.errors import NotReadyError

    with pytest.raises(NotReadyError, match="not in a git checkout"):
        refresher.refresh(registry.get("plain"))
    registry.close()


def test_two_refreshes_never_run_git_at_once(world, monkeypatch):
    from abkit.control.errors import ConflictError

    entered, release = threading.Event(), threading.Event()
    real = checkout.fetch_upstream

    def slow(repository, **kwargs):
        entered.set()
        release.wait(10)
        return real(repository, **kwargs)

    monkeypatch.setattr(checkout, "fetch_upstream", slow)
    handle = world.registry.get("demo")
    first = threading.Thread(target=world.refresher.refresh, args=(handle,))
    first.start()
    assert entered.wait(10)
    with pytest.raises(ConflictError, match="already running"):
        world.refresher.refresh(handle)
    release.set()
    first.join(10)


def test_the_fetch_holds_no_editor_lock_and_the_merge_and_reload_do(world, monkeypatch):
    handle = world.registry.get("demo")
    seen: dict[str, list[bool]] = {"fetch": [], "merge": [], "reload": []}
    real_fetch, real_merge, real_reload = (
        checkout.fetch_upstream,
        checkout.merge_fast_forward,
        handle.reload,
    )

    _refresh, merge_lock = world.refresher._locks(world.refresher.repository_of(handle))

    def fetch(repository, **kwargs):
        seen["fetch"].append(handle.editor_lock.locked() or merge_lock.locked())
        return real_fetch(repository, **kwargs)

    def merge(repository, **kwargs):
        seen["merge"].append(handle.editor_lock.locked() and merge_lock.locked())
        return real_merge(repository, **kwargs)

    def reload():
        seen["reload"].append(handle.editor_lock.locked())
        return real_reload()

    monkeypatch.setattr(checkout, "fetch_upstream", fetch)
    monkeypatch.setattr(checkout, "merge_fast_forward", merge)
    monkeypatch.setattr(handle, "reload", reload)
    world.refresher.refresh(handle)
    assert seen == {"fetch": [False], "merge": [True], "reload": [True]}


def test_a_job_started_during_the_fetch_blocks_the_merge(world, monkeypatch):
    """The busy check runs AFTER the fetch, under the merge lock (review R1)."""
    head = git(world.project, "rev-parse", "HEAD")
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    monkeypatch.setenv("STUB_SLEEP", "3")
    real = checkout.fetch_upstream
    job: dict = {}

    def fetch_then_spawn(repository, **kwargs):
        upstream = real(repository, **kwargs)
        job.update(call(world.client, "run_experiment", {"name": EXP}, who=ANALYST))
        return upstream

    monkeypatch.setattr(checkout, "fetch_upstream", fetch_then_spawn)
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert "while a job reads it" in reply["error"]
    assert git(world.project, "rev-parse", "HEAD") == head
    wait_done(world.store, job["job_id"])


def test_no_job_spawns_while_a_merge_holds_the_checkout(world):
    from abkit.control.errors import ConflictError

    handle = world.registry.get("demo")
    repository = world.refresher.repository_of(handle)
    _refresh, merge = world.refresher._locks(repository)
    world.refresher.git_timeout = 0.2
    with merge:
        with pytest.raises(ConflictError, match="being refreshed"):
            with world.refresher.spawn_guard(handle):
                pass
        reply = call(world.client, "run_experiment", {"name": EXP}, who=ANALYST)
    assert "being refreshed" in reply["error"]


def test_a_failure_after_the_merge_still_reloads(world, monkeypatch):
    """The merge landed, then a later step failed: the served config follows
    the disk anyway, and the loop does not leave it behind (review R2)."""
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    real = checkout.merge_fast_forward

    def merge_then_fail(repository, **kwargs):
        real(repository, **kwargs)
        raise checkout.GitError("boom after the merge", transient=True)

    monkeypatch.setattr(checkout, "merge_fast_forward", merge_then_fail)
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert "moved anyway and the config was re-read" in reply["error"]
    assert call(world.client, "get_experiment", {"name": EXP}, who=ANALYST)["alpha"] == 0.02


def test_a_local_delete_is_not_resurrected_by_a_refresh(world):
    """git would write a deleted-but-uncommitted file back (review R3)."""
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    preview = _preview(world)
    assert call(
        world.client,
        "propose_experiment_delete",
        {"name": EXP, "confirm_token": preview["confirm_token"]},
        who=ADMIN,
    ).get("applied")
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert "deleted in this checkout and not committed" in reply["error"]
    assert not (world.project / EXP_FILE).exists()
    assert EXP not in {
        r["name"] for r in call(world.client, "list_experiments", {}, who=ANALYST)["experiments"]
    }


def test_a_leftover_index_lock_is_reported(world):
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    (world.project / ".git" / "index.lock").write_text("")
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert "index.lock" in reply["error"] and "previous config stays served" in reply["error"]


def test_no_repository_hook_runs_on_the_server(world):
    marker = world.project.parent / "hook-ran"
    hook = world.project / ".git" / "hooks" / "post-merge"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    assert call(world.client, "refresh_project", {}, who=ANALYST)["moved"] is True
    assert not marker.exists()


def test_git_output_is_summarized_for_the_caller_and_logged_in_full(world):
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    readme = world.project / "README.md"
    readme.write_text(readme.read_text() + "\nlocal note\n")
    git(world.project, "commit", "-q", "-am", "a local commit")
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert "git refused the fast-forward" in reply["error"]
    assert str(world.project) not in reply["error"]
    assert any(
        "Not possible to fast-forward" in line or "fast-forward" in line for line in world.logged
    )


def test_transient_and_refused_failures_are_told_apart(world, monkeypatch):
    from abkit.control.errors import ConflictError, UnavailableError

    handle = world.registry.get("demo")

    def fails(transient):
        def fetch(repository, **kwargs):
            raise checkout.GitError("nope", transient=transient)

        return fetch

    monkeypatch.setattr(checkout, "fetch_upstream", fails(True))
    with pytest.raises(UnavailableError):
        world.refresher.refresh(handle)
    monkeypatch.setattr(checkout, "fetch_upstream", fails(False))
    with pytest.raises(ConflictError):
        world.refresher.refresh(handle)
    world.logged.clear()
    world.refresher.refresh_all()
    assert any("skipped" in line for line in world.logged)
    monkeypatch.setattr(checkout, "fetch_upstream", fails(True))
    world.logged.clear()
    world.refresher.refresh_all()
    assert any("failed" in line and "skipped" not in line for line in world.logged)


def test_the_loop_audits_every_project_it_moved(world):
    _push_change(world, "alpha: 0.05\n", "alpha: 0.02\n")
    world.refresher.refresh_all()
    [row] = [r for r in audit_rows(world.warehouse) if r["action"] == "checkout_moved"]
    assert row["actor"] is None and row["via"] == "system" and row["outcome"] == "ok"


def test_an_operators_ssh_configuration_is_respected(world):
    git(world.project, "config", "core.sshCommand", "ssh -i /keys/deploy")
    assert checkout._ssh_configured(world.project, 10)
    assert "GIT_SSH_COMMAND" not in checkout.git_env(ssh_configured=True)


def test_a_checkout_git_will_not_read_is_reported_not_called_absent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "broken"]).exit_code == 0
    (tmp_path / "broken" / ".git").write_text("gitdir: /nowhere\n")
    with pytest.raises(checkout.GitError):
        checkout.repository_root(tmp_path / "broken")


# ── the units ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("raw", "seconds"), [("60", 60), ("90s", 90), ("5m", 300), ("1h", 3600)])
def test_the_refresh_interval_parses(raw, seconds):
    assert parse_interval_seconds(raw) == seconds


@pytest.mark.parametrize("raw", ["5", "1d", "soon", "-60s"])
def test_a_bad_refresh_interval_is_refused(raw):
    with pytest.raises(ValueError):
        parse_interval_seconds(raw)


def test_git_output_never_carries_a_credential():
    assert checkout._mask("fatal: https://bot:ghp_x@github.com/o/r.git") == (
        "fatal: https://***@github.com/o/r.git"
    )


def test_git_never_prompts_and_gets_no_server_secret(monkeypatch):
    monkeypatch.setenv("ABK_SERVE_CONFIRM_SECRET", "x" * 40)
    env = checkout.git_env()
    assert env["GIT_TERMINAL_PROMPT"] == "0" and "BatchMode=yes" in env["GIT_SSH_COMMAND"]
    assert not [k for k in env if k.startswith("ABK_SERVE_")]


# ── the switches ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"enable_writes": False}, "needs --enable-writes"),
        ({"replicas": 2}, "cannot serve --replicas 2"),
        ({"config_writes": "git"}, "must be 'local' or 'pr'"),
        ({"config_writes": "pr"}, "needs --git-repo"),
        ({"config_writes": "pr", "git_repo": "o/n"}, "needs ABK_SERVE_GIT_TOKEN"),
        ({"config_writes": "pr", "git_repo": "o/n", "git_token": MCP_TOKEN}, "must differ"),
        (
            {
                "config_writes": "pr",
                "git_repo": "o/n",
                "git_token": "t" * 30,
                "git_api_url": "http://gh.corp/api/v3",
            },
            "must be https",
        ),
        ({"git_repo": "o/n"}, "used only by --config-writes pr"),
        ({"checkout_refresh": 5.0}, "at least 10s"),
        ({"replicas": 0}, "at least 1"),
    ],
)
def test_the_settings_refuse_what_cannot_work(tmp_path, overrides, needle):
    with pytest.raises(ServeError, match=needle):
        _settings(tmp_path, **overrides)


def test_without_config_writes_no_proposal_tool_is_listed(world):
    from abkit.mcp.declarations import for_door

    names = {t.name for t in for_door("hosted", writes=True)}
    assert "refresh_project" in names and "propose_experiment_change" not in names
    reply = call(world.client, "list_proposals", {}, who=ANALYST)
    assert reply["mode"] == "local"  # and with it they are


def test_a_server_with_writes_but_no_config_store_lists_no_proposal_tool(world):
    import anyio

    from abkit.mcp.server import build_server

    handle_writes = dataclasses.replace(world.writes, config_store=None)
    server = build_server(world.registry, door="hosted", writes=handle_writes)

    async def listing():
        return await server.list_tools()

    names = {tool.name for tool in anyio.run(listing)}
    assert "refresh_project" in names and "get_job" in names
    assert not {n for n in names if n.startswith("propose_")} and "list_proposals" not in names


def test_the_cli_refuses_a_bad_interval(tmp_path):
    reply = runner.invoke(cli, ["serve", "--project", str(tmp_path), "--checkout-refresh", "1d"])
    assert reply.exit_code != 0 and "--checkout-refresh" in reply.output


def test_the_lifespan_runs_and_stops_the_loop(world):
    settings = _settings(
        world.project, checkout_refresh=30.0, enable_writes=False, config_writes=None
    )
    registry = open_projects(settings)  # the app's lifespan closes it
    calls: list[str] = []

    class Fake:
        def start(self, interval):
            calls.append(f"start {interval:g}")

        def stop(self):
            calls.append("stop")

    with TestClient(build_app(registry, settings, log=lambda _l: None, refresher=Fake())):
        assert calls == ["start 30"]
    assert calls == ["start 30", "stop"]


def test_no_proposal_takes_the_pipeline_lock_in_process(world, monkeypatch):
    from abkit.database.internal_tables import InternalTablesManager

    def forbidden(*_a, **_k):
        raise AssertionError("a proposal took the pipeline lock in-process")

    for name in ("acquire_lock", "release_lock", "clear_lock"):
        monkeypatch.setattr(InternalTablesManager, name, forbidden)
    monkeypatch.setattr(type(world.warehouse), "try_acquire_lock", forbidden)
    before = source(world)
    assert "error" not in call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": _bump_alpha(before["yaml"]), "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert "error" not in call(world.client, "refresh_project", {}, who=ANALYST)
    preview = _preview(world)
    assert "error" not in call(
        world.client,
        "propose_experiment_delete",
        {"name": EXP, "confirm_token": preview["confirm_token"]},
        who=ADMIN,
    )


def test_redaction_strips_the_root_and_the_dashboards_hint(world):
    from abkit.control.errors import InvalidRequestError
    from abkit.control.proposals import redact_paths

    handle = world.registry.get("demo")
    root = str(handle.project_root.resolve())
    with pytest.raises(InvalidRequestError) as caught:
        with redact_paths(handle):
            raise InvalidRequestError(
                f"not found: {root}/sql/x.sql in {root}\n(save it anyway to keep the text — "
                "`abk run` will refuse it until these are fixed)"
            )
    assert str(caught.value) == "not found: sql/x.sql in <project>"


def test_stripping_stops_at_a_path_boundary_across_roots(tmp_path):
    from abkit.control.proposals import strip_server_paths

    growth, growth_eu = tmp_path / "growth", tmp_path / "growth-eu"
    text = f"Skipping {growth_eu}/experiments/x.yml; {growth}.bak/a.yml; in {growth}"
    for roots in ([growth, growth_eu], [growth_eu, growth]):  # order must not matter
        assert strip_server_paths(text, roots) == (
            f"Skipping experiments/x.yml; {growth}.bak/a.yml; in <project>"
        )
    assert strip_server_paths("a/b /c", [Path("/")]) == "a/b /c"  # a root of / is no root


def test_a_successful_reply_names_a_broken_sibling_without_the_server_path(world):
    """The reload after a write warns about a sibling YAML that will not load,
    and discovery names it by its absolute path (APP-9 review)."""
    (world.project / "experiments" / "broken.yml").write_text("name: [unclosed\n")
    before = source(world)
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": _bump_alpha(before["yaml"]), "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert reply["applied"] is True, reply
    warned = " ".join(reply["warnings"])
    assert "broken.yml" in warned, reply["warnings"]  # the warning itself survives
    root = world.registry.get("demo").project_root
    assert str(root.resolve()) not in warned and str(root) not in warned


# ── review round 2 ──────────────────────────────────────────────────────────


def _two_projects_in_one_repo(world):
    """A second project committed upstream, pulled into the served checkout."""
    import os

    cwd = os.getcwd()
    os.chdir(world.author)
    try:
        assert runner.invoke(cli, ["init", "second"]).exit_code == 0
    finally:
        os.chdir(cwd)
    git(world.author, "add", "-A")
    git(world.author, "commit", "-q", "-m", "a second project")
    git(world.author, "push", "-q")
    git(world.project, "pull", "-q", "--ff-only")
    settings = _settings(
        world.project,
        projects=(world.project, world.project / "second"),
        enable_writes=False,
        config_writes=None,
    )
    registry = open_projects(settings)
    logged: list[str] = []
    return registry, CheckoutRefresher(registry, logged.append), logged


def test_a_refresh_reloads_every_project_in_the_repository(world):
    registry, refresher, _logged = _two_projects_in_one_repo(world)
    second_file = world.author / "second" / EXP_FILE
    second_file.write_text(second_file.read_text().replace("alpha: 0.05\n", "alpha: 0.02\n"))
    git(world.author, "commit", "-q", "-am", "change the second project")
    git(world.author, "push", "-q")
    reply = refresher.refresh(registry.get("demo"))  # asked for the FIRST project
    assert sorted(reply["projects"]) == ["demo", "second"]
    assert registry.get("second").require_experiment(EXP)[1].alpha == 0.02
    registry.close()


def test_a_reload_that_fails_after_a_move_is_loud_and_retried(world):
    _push_change(world, "alpha: 0.05\n", "alpha: [not, a, number]\n")
    world.refresher.refresh_all()
    assert any("RELOAD FAILED" in line for line in world.logged)
    assert world.registry.get("demo").require_experiment(EXP)[1].alpha == 0.05
    world.logged.clear()
    world.refresher.refresh_all()  # nothing new upstream: the reload is still owed
    assert any("RELOAD FAILED" in line for line in world.logged)
    _push_change(world, "alpha: [not, a, number]\n", "alpha: 0.02\n")
    world.logged.clear()
    world.refresher.refresh_all()
    assert not any("RELOAD FAILED" in line for line in world.logged)
    assert world.registry.get("demo").require_experiment(EXP)[1].alpha == 0.02


def _local_delete(world):
    preview = _preview(world)
    assert call(
        world.client,
        "propose_experiment_delete",
        {"name": EXP, "confirm_token": preview["confirm_token"]},
        who=ADMIN,
    ).get("applied")


def test_a_deletion_committed_upstream_lets_the_refresh_through(world):
    _local_delete(world)
    git(world.author, "rm", "-q", EXP_FILE.as_posix())
    git(world.author, "commit", "-q", "-m", "delete upstream too")
    git(world.author, "push", "-q")
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert reply.get("moved") is True, reply
    assert not (world.project / EXP_FILE).exists()


def test_an_upstream_move_cannot_carry_a_deleted_experiment_back(world):
    _local_delete(world)
    (world.author / "experiments" / "sub").mkdir()
    git(world.author, "mv", EXP_FILE.as_posix(), f"experiments/sub/{EXP}.yml")
    git(world.author, "commit", "-q", "-m", "reorganise")
    git(world.author, "push", "-q")
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert "deleted in this checkout and not committed" in reply["error"]
    assert not (world.project / "experiments" / "sub").exists()


def test_a_rename_refused_for_role_is_audited_as_denied(world):
    before = source(world)
    renamed = before["yaml"].replace(f"name: {EXP}", "name: renamed_one")
    call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": renamed, "base_digest": before["digest"]},
        who=ANALYST,
    )
    [row] = proposal_rows(world, "propose_experiment_change")
    assert row["outcome"] == "denied"


@pytest.mark.parametrize(
    "template",
    ['{{ "x" * 3*10**9 }}', "{{ 'x' * 2000000 }}", "{{ 2 ** 100000 }}", "{{ [1] * 10**7 }}"],
)
def test_the_cheapest_allocation_one_liners_are_refused(template):
    """A floor, not a bound: ``ljust``, ``format`` and big-int towers still
    allocate in-process. The bound is the child process
    (``test_a_template_cannot_spend_the_servers_cpu``)."""
    from abkit.loaders.query_template import QueryTemplate, TemplateRenderError

    with pytest.raises(TemplateRenderError, match="not allowed in SQL"):
        QueryTemplate().render(template, {})


def test_the_refresher_resolves_every_project_at_start(world):
    settings = _settings(world.project, enable_writes=False, config_writes=None)
    registry = open_projects(settings)
    refresher = build_refresher(registry, settings, lambda _l: None)
    assert set(refresher._repo_of) == {"demo"} and refresher._served_head
    registry.close()


def test_a_commit_made_in_the_checkout_is_served_after_a_refresh(world):
    path = world.project / EXP_FILE
    path.write_text(path.read_text().replace("alpha: 0.05\n", "alpha: 0.03\n"))
    git(world.project, "commit", "-q", "-am", "an operator's own commit")
    git(world.project, "push", "-q")  # upstream agrees, so nothing to merge
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert reply["moved"] is False  # THIS refresh moved nothing
    assert call(world.client, "get_experiment", {"name": EXP}, who=ANALYST)["alpha"] == 0.03
    [row] = [r for r in audit_rows(world.warehouse) if r["action"] == "checkout_moved"]
    assert "a commit or pull made in the checkout" in row["detail"] and row["via"] == "system"
    assert any("a commit or pull made in the checkout" in line for line in world.logged)


def test_the_deletion_check_survives_odd_paths(world):
    """A leading space on the FIRST listed path (``_git`` strips by default; a
    root-level file sorts first) and a non-UTF-8 name (``-z`` does not quote):
    both sides must still meet, and nothing raises outside GitError (review
    round 3)."""
    names = (" lead.yml", "lat\udce9.yml")
    for name in names:
        (world.author / name).write_bytes(b"x: 1\n")
    git(world.author, "add", "-A")
    git(world.author, "commit", "-q", "-m", "odd names")
    git(world.author, "push", "-q")
    git(world.project, "pull", "-q", "--ff-only")
    for name in names:
        (world.project / name).unlink()
        (world.author / name).write_bytes(b"x: 1\ny: 2\n")
    git(world.author, "commit", "-q", "-am", "touch them upstream")
    git(world.author, "push", "-q")
    checkout.fetch_upstream(world.project)
    assert checkout._resurrected(world.project, 30) == sorted(names)


def test_a_move_that_also_rewrites_the_file_is_still_caught(world):
    _local_delete(world)
    (world.author / "experiments" / "sub").mkdir()
    old = world.author / EXP_FILE
    (world.author / "experiments" / "sub" / f"{EXP}.yml").write_text(
        "\n".join(f"line_{i}: {i}" for i in range(60)) + "\n"
    )
    old.unlink()
    git(world.author, "add", "-A")
    git(world.author, "commit", "-q", "-m", "move and rewrite")
    git(world.author, "push", "-q")
    reply = call(world.client, "refresh_project", {}, who=ANALYST)
    assert "deleted in this checkout and not committed" in reply["error"]


def test_a_template_that_lands_cheap_cannot_explode_in_a_later_read(world, monkeypatch):
    """Validation renders under a FIXTURE (`data_database` is `__data__`); a
    template can branch on that, pass cheaply, and explode when a report
    renders it with real values. `abk serve` bounds every render in its
    process, so the later read is bounded too."""
    import abkit.loaders.query_template as qt
    from abkit.control import queries

    monkeypatch.setattr(qt, "DEFAULT_RENDER_BOUNDS", qt.RenderBounds(cpu_seconds=1))
    assert qt._PROCESS_BOUNDS is not None, "abk serve must bound every render"
    before = source(world)
    sleeper = (
        "{% if data_database != '__data__' %}"
        "{% for i in range(100000) %}{% for j in range(100000) %}{% endfor %}{% endfor %}"
        "{% endif %}SELECT user_id, variant, exposure_ts FROM t"
    )
    landed = before["yaml"].replace(
        "  query_file: sql/example_assignment.sql", f'  query: "{sleeper}"'
    )
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": landed, "base_digest": before["digest"]},
        who=ANALYST,
    )
    assert "error" not in reply, reply  # cheap under the fixture: it lands
    started = time.monotonic()
    try:
        queries.report_payload(world.registry.get("demo"), EXP)
    except Exception:  # noqa: BLE001 — refusing is fine; burning CPU is not
        pass
    assert time.monotonic() - started < 20


def test_a_second_change_while_one_applies_is_refused_not_queued(world):
    handle = world.registry.get("demo")
    before = source(world)
    assert handle.editor_lock.acquire(timeout=5)
    try:
        started = time.monotonic()
        reply = call(
            world.client,
            "propose_experiment_change",
            {"name": EXP, "yaml": _bump_alpha(before["yaml"]), "base_digest": before["digest"]},
            who=ANALYST,
        )
        assert "being applied" in reply["error"]
        assert time.monotonic() - started < 5
    finally:
        handle.editor_lock.release()

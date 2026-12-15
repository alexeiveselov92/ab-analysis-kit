"""The M17 exit gate (m17-implementation-plan.md §4 APP-9).

One real platform, the way a deployment runs it:

* ``abk serve`` started through its CLI (flags + ``ABK_SERVE_*`` env) on a
  real Uvicorn socket, serving TWO projects from one git checkout, with
  writes on and ``--config-writes pr`` against a fake GitHub;
* a real ClickHouse (testcontainers) that the server AND its ``abk run``
  children both reach — the in-memory fakes cannot carry a job's rows back to
  the server that spawned it, so this is the only place the whole loop closes;
* a scripted gateway client: plain HTTP that adds the bearer and the identity
  header, exactly what the gateway in front of a deployment adds.

What it proves:

1. **The read tools agree with ``abk run --report`` on every verdict**, in both
   projects, on both doors (``/mcp`` and ``/api/v1``) and on the hosted
   ``/report/<p>/<e>`` page — the same experiment names in two projects, each
   reading its own warehouse tables.
2. **The product manager's path end to end**: ``plan_metric_candidates`` →
   ``plan_draft`` → ``propose_experiment_create`` (a pull request) → merge →
   ``refresh_project`` → ``run_experiment`` (a real ``abk run`` child) →
   ``get_readout``, which then agrees with ``abk run --report`` too.
3. **A whole-session spy**: nothing in the serving process takes or frees the
   pipeline lock, and nothing under ``abkit.control`` / ``abkit.serve`` /
   ``abkit.mcp`` imports ``abkit.stats`` at run time (the static half is
   ``tests/control/test_control_gates.py``). Every test asserts it at its own
   end, so the claim holds however xdist splits the module.

Marked ``integration`` and skipped without Docker or the extras. CI's E2E job
runs it with ``ABK_REQUIRE_DOCKER=1``, where a missing Docker OR a missing extra
is a failure, never a skip. The spy itself is ``tests/_helpers/session_spy.py``;
the proof it bites is ``tests/control/test_session_spy.py`` (no Docker).
"""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

#: CI's E2E job sets ABK_REQUIRE_DOCKER=1, where a missing extra must FAIL the
#: gate rather than skip it and leave the job green with nothing run.
_REQUIRED = os.environ.get("ABK_REQUIRE_DOCKER") == "1"


def _need(module: str, extra: str) -> object:
    if _REQUIRED:
        return importlib.import_module(module)
    return pytest.importorskip(module, reason=f"the {extra} extra is not installed")


_need("mcp", "serve")
_need("uvicorn", "serve")
testcontainers_clickhouse = _need("testcontainers.clickhouse", "integration")
_need("clickhouse_driver", "clickhouse")

from abkit.control.commands import CLI_BOOTSTRAP  # noqa: E402
from tests._helpers.clickhouse import (  # noqa: E402
    CLICKHOUSE_IMAGE,
    SKIP_WITHOUT_DOCKER,
    iter_seed_statements,
)
from tests._helpers.session_spy import SessionSpy  # noqa: E402
from tests.serve.test_pr_proposals import REPO, TOKEN, FakeGitHub, _serve  # noqa: E402

pytestmark = [
    SKIP_WITHOUT_DOCKER,
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="POSIX job spawning"),
]

EXP = "example_signup_test"
PROJECTS = ("demo", "growth")
#: The second project keeps its `_ab_*` tables apart; the fact tables are shared.
INTERNAL_DB = {"demo": "abkit_internal", "growth": "abkit_internal_growth"}
NEW_EXP = "signup_flow_v2"

MCP_TOKEN = "mcp-" + "m" * 28
WEB_TOKEN = "web-" + "w" * 28
MCP_ID, WEB_ID = "X-Gateway-User", "X-Gateway-Web-User"
ANALYST, OPERATOR, ADMIN, READER = "pm@x.io", "ops@x.io", "adm@x.io", "viewer@x.io"
ABK = [sys.executable, "-c", CLI_BOOTSTRAP]
JOB_DEADLINE = 240.0
_PAYLOAD_RE = re.compile(r"window\.__ABK_PLATFORM_CONFIG__ = (.*?);</script>", re.DOTALL)
_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@x.io", "-c", "commit.gpgsign=false"]


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run([*_GIT, *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def abk(cwd: Path, *args: str) -> str:
    """A typed ``abk …`` in *cwd*: its own process, this interpreter's abkit."""
    done = subprocess.run([*ABK, *args], cwd=cwd, capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, f"abk {' '.join(args)}\n{done.stdout}\n{done.stderr}"
    return done.stdout


# ── the gateway client ───────────────────────────────────────────────────────


class Gateway:
    """What the gateway does for a caller: the bearer and the identity header."""

    def __init__(self, base: str) -> None:
        self.base = base

    def _send(self, req: urllib.request.Request) -> tuple[int, Any]:
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 — loopback
                body = resp.read().decode()
                status = resp.status
        except urllib.error.HTTPError as exc:
            body, status = exc.read().decode(), exc.code
        try:
            return status, json.loads(body)
        except ValueError:
            return status, body

    def call(self, tool: str, arguments: dict, who: str | None = ANALYST) -> dict:
        """One MCP ``tools/call``; the tool's JSON, or ``{"error": text}``."""
        headers = {
            "Authorization": f"Bearer {MCP_TOKEN}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if who is not None:
            headers[MCP_ID] = who
        body = {
            "jsonrpc": "2.0",
            "id": "1",
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        req = urllib.request.Request(
            self.base + "/mcp", data=json.dumps(body).encode(), headers=headers, method="POST"
        )
        status, reply = self._send(req)
        assert status == 200, (tool, status, reply)
        result = reply["result"]
        text = result["content"][0]["text"]
        return {"error": text} if result["isError"] else json.loads(text)

    def web(self, path: str, who: str = ANALYST) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {WEB_TOKEN}", WEB_ID: who}
        return self._send(urllib.request.Request(self.base + path, headers=headers))

    def health(self) -> int:
        try:
            with urllib.request.urlopen(self.base + "/health", timeout=2) as resp:  # noqa: S310
                return resp.status
        except (OSError, urllib.error.URLError):
            return 0


# ── the platform ─────────────────────────────────────────────────────────────


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _baked(html: str) -> dict:
    """The saved report's baked replies (the web page's own reads)."""
    match = _PAYLOAD_RE.search(html)
    assert match, "no baked config in the page"
    return json.loads(match.group(1))["snapshot"]


def _verdicts_of_report(snapshot: dict) -> list[tuple]:
    """Every vs-control verdict the saved report's Results tab shows."""
    exp = f"/projects/{snapshot['project']}/experiments/{snapshot['experiment']}"
    results = snapshot["replies"][f"{exp}/results"]
    return sorted(
        (
            c["metric"],
            results["control"],
            p["treatment"],
            p["verdict"],
            p["pvalue"],
            p["effect"],
            p["alpha"],
        )
        for c in results["comparisons"]
        for p in c["pairs"]
        if p.get("verdict") is not None  # the readout verdicts decision metrics only
    )


def _verdicts_of_readout(readout: dict) -> list[tuple]:
    return sorted(
        (v["metric"], v["name_1"], v["name_2"], v["verdict"], v["pvalue"], v["effect"], v["alpha"])
        for v in readout["verdicts"]
    )


def report_verdicts(project: Path, experiment: str, out: Path) -> list[tuple]:
    """``abk run --report``: what a terminal bakes for this experiment now."""
    abk(project, "run", "--select", experiment, "--report", str(out))
    return _verdicts_of_report(_baked(out.read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def platform(tmp_path_factory):
    root = tmp_path_factory.mktemp("m17")
    with testcontainers_clickhouse.ClickHouseContainer(CLICKHOUSE_IMAGE) as ch:
        conn = {
            "host": ch.get_container_host_ip(),
            "port": int(ch.get_exposed_port(9000)),
            "user": ch.username,
            "password": ch.password,
        }
        with contextlib.ExitStack() as cleanup:
            world = _build(root, conn, cleanup)
            yield world
            world["stop"]()  # the checked shutdown; the stack then unwinds the rest


def _build(  # noqa: PLR0915 — one scenario, in order
    root: Path, conn: dict, cleanup: contextlib.ExitStack
) -> dict:
    """Every piece it installs is registered on *cleanup* BEFORE it is
    installed, so a set-up that fails half-way (a health timeout, a git error)
    never leaves the spy, the env or a thread behind for the next module."""
    from clickhouse_driver import Client

    # ── one config repository holding two projects; a served checkout of it
    seed = root / "seed"
    seed.mkdir()
    for name in PROJECTS:
        abk(seed, "init", name)
        profile = seed / name / "profiles.yml"
        text = profile.read_text()
        for old, new in (
            ("host: localhost", f"host: {conn['host']}"),
            ("port: 9000", f"port: {conn['port']}"),
            ("user: default", f"user: {conn['user']}"),
            ('password: ""', f'password: "{conn["password"]}"'),
            ("internal_database: abkit_internal ", f"internal_database: {INTERNAL_DB[name]} "),
        ):
            assert old in text, old
            text = text.replace(old, new, 1)
        profile.write_text(text)
        if name == "growth":
            experiment = seed / name / "experiments" / f"{EXP}.yml"
            text = experiment.read_text()
            assert "\nalpha: 0.05\n" in text
            experiment.write_text(text.replace("\nalpha: 0.05\n", "\nalpha: 0.01\n"))
    git(seed, "init", "-q", "-b", "main")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(root, "clone", "-q", "--bare", str(seed), "origin.git")
    git(root, "clone", "-q", "origin.git", "served")
    git(root, "clone", "-q", "origin.git", "author")
    served = root / "served"

    client = Client(**conn)
    cleanup.callback(client.disconnect)
    for statement in iter_seed_statements(
        (seed / "demo" / "seed" / "seed_dataset.clickhouse.sql").read_text()
    ):
        client.execute(statement)

    # ── the first computation: a typed `abk run --report` in each project
    reports = {
        name: report_verdicts(served / name, EXP, root / f"{name}-first.html") for name in PROJECTS
    }

    fake = FakeGitHub(
        {
            path: (seed / path).read_bytes()
            for path in git(seed, "ls-files").splitlines()
            if path.split("/", 1)[0] in PROJECTS
        }
    )
    forge = _serve(fake)
    cleanup.callback(forge.shutdown)

    # ── the server: the real CLI, on a real socket, in this process (for the spy)
    port = _free_port()
    env = {
        "ABK_SERVE_MCP_TOKEN": MCP_TOKEN,
        "ABK_SERVE_WEB_TOKEN": WEB_TOKEN,
        "ABK_SERVE_CONFIRM_SECRET": "c" * 40,
        "ABK_SERVE_SETTINGS_SECRET": "s" * 40,
        "ABK_SERVE_GIT_TOKEN": TOKEN,
        "ABK_SERVE_ANALYSTS": ANALYST,
        "ABK_SERVE_OPERATORS": OPERATOR,
        "ABK_SERVE_ADMINS": ADMIN,
    }
    mp = pytest.MonkeyPatch()
    cleanup.callback(mp.undo)
    for key, value in env.items():
        mp.setenv(key, value)

    import uvicorn

    import abkit.serve.server as server_mod

    holder: dict[str, Any] = {}

    def run_in_thread(app, *, host, port, log_level, lifespan):  # noqa: ANN001
        server = uvicorn.Server(
            uvicorn.Config(app, host=host, port=port, log_level=log_level, lifespan=lifespan)
        )
        holder["server"] = server
        server.run()

    mp.setattr(server_mod, "_uvicorn_run", lambda: run_in_thread)
    spy = SessionSpy()
    cleanup.callback(spy.uninstall)
    spy.install()

    from abkit.cli.main import cli

    argv = [
        "serve",
        *(arg for name in PROJECTS for arg in ("--project", str(served / name))),
        "--port",
        str(port),
        "--mcp-identity-header",
        MCP_ID,
        "--web-identity-header",
        WEB_ID,
        "--enable-writes",
        "--config-writes",
        "pr",
        "--git-repo",
        REPO,
        "--git-api-url",
        f"http://127.0.0.1:{forge.server_address[1]}",
        "--tool-timeout",
        "120",
    ]
    errors: list[BaseException] = []

    def serve() -> None:
        try:
            cli.main(args=argv, prog_name="abk", standalone_mode=False)
        except BaseException as exc:  # noqa: BLE001 — surfaced by the fixture
            errors.append(exc)

    thread = threading.Thread(target=serve, name="abk-serve", daemon=True)

    def halt() -> None:
        if "server" in holder:
            holder["server"].should_exit = True
        thread.join(timeout=60)

    cleanup.callback(halt)
    thread.start()
    gateway = Gateway(f"http://127.0.0.1:{port}")
    deadline = time.monotonic() + 120
    while gateway.health() != 200:
        assert not errors, errors
        # a lifespan that fails at start-up makes uvicorn.Server.run RETURN
        # (only uvicorn.run exits 3, and it is replaced here)
        assert thread.is_alive(), "abk serve exited before /health answered"
        assert time.monotonic() < deadline, "abk serve did not come up"
        time.sleep(0.2)

    def stop() -> None:
        """A CHECKED shutdown: the lifespan's teardown (stores, pools, the job
        manager) runs under the spy too, and the server must really exit."""
        halt()
        assert not thread.is_alive(), "abk serve did not shut down"
        assert errors == [], errors
        spy.assert_clean()

    return {
        "gateway": gateway,
        "served": served,
        "author": root / "author",
        "fake": fake,
        "reports": reports,
        "spy": spy,
        "root": root,
        "stop": stop,
        "thread": thread,
    }


# ── 1. the read tools agree with the report ─────────────────────────────────


@pytest.mark.parametrize("project", PROJECTS)
def test_every_door_agrees_with_abk_run_report(platform, project):
    gw, expected = platform["gateway"], platform["reports"][project]
    assert expected, "the report baked no verdict — the comparison would be vacuous"
    # the projects must DIFFER (growth declares alpha 0.01), or a door serving
    # the wrong project's page or row would pass both parametrizations
    assert platform["reports"]["demo"] != platform["reports"]["growth"]

    listed = gw.call("list_projects", {})
    assert sorted(p["name"] for p in listed["projects"]) == sorted(PROJECTS)

    mcp = gw.call("get_readout", {"name": EXP, "project": project})
    assert _verdicts_of_readout(mcp["readout"]) == expected

    status, web = gw.web(f"/api/v1/projects/{project}/experiments/{EXP}/readout")
    assert status == 200, web
    assert web == mcp  # the two doors answer from one read

    status, page = gw.web(f"/report/{project}/{EXP}")
    assert status == 200 and isinstance(page, str)
    assert _verdicts_of_report(_baked(page)) == expected

    rows = gw.call("list_experiments", {"project": project})["experiments"]
    [row] = [r for r in rows if r["name"] == EXP]
    headline = (row["main_metric"], row["verdict"], row["pvalue"], row["alpha"])
    assert headline in {(v[0], v[3], v[4], v[6]) for v in expected}

    platform["spy"].assert_clean()


def test_each_project_reads_its_own_tables(platform):
    """Same experiment name in two projects, two `_ab_*` schemas: the growth copy
    declares alpha 0.01, so a door reading the wrong project's rows shows it."""
    gw = platform["gateway"]
    alphas = {
        project: {
            v["alpha"]
            for v in gw.call("get_readout", {"name": EXP, "project": project})["readout"][
                "verdicts"
            ]
        }
        for project in PROJECTS
    }
    assert alphas["growth"] and alphas["demo"]
    assert max(alphas["growth"]) < min(alphas["demo"]), alphas
    platform["spy"].assert_clean()


# ── 2. the product manager's path ───────────────────────────────────────────


DRAFT = {
    "name": NEW_EXP,
    "variants": ["control", "treatment"],
    "start_ts": "2024-07-01",
    "duration_days": 14,
    "traffic_per_day": 1000,
    # the candidates are ranked against the draft's design; its own main
    # metric is replaced by the winner below
    "comparisons": [{"metric": "example_signup_cr", "is_main_metric": True}],
}


def _push_merge(author: Path, files: dict[str, bytes]) -> None:
    """What the repository's merge button does to ``origin``."""
    git(author, "pull", "-q", "origin", "main")
    for name, data in files.items():
        target = author / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    git(author, "add", "-A")
    git(author, "commit", "-q", "-m", "merge the proposal")
    git(author, "push", "-q", "origin", "main")


def _wait_job(gw: Gateway, job_id: str, project: str) -> dict:
    deadline = time.monotonic() + JOB_DEADLINE
    while time.monotonic() < deadline:
        job = gw.call("get_job", {"job_id": job_id, "project": project})
        assert "error" not in job, job
        if job["status"] != "running":
            return job
        time.sleep(0.5)
    raise AssertionError(f"job {job_id} did not finish")


def test_the_product_managers_path(platform):
    gw, served, fake = platform["gateway"], platform["served"], platform["fake"]
    project = "demo"

    # 1. which metric could this experiment move?
    candidates = gw.call(
        "plan_metric_candidates",
        {"draft": DRAFT, "metrics": ["example_signup_cr", "example_arpu"], "project": project},
    )
    assert "error" not in candidates, candidates
    ranked = [c["metric"] for c in candidates["candidates"]]
    assert sorted(ranked) == ["example_arpu", "example_signup_cr"]
    main = ranked[0]

    # 2. size it; the draft comes back as YAML with an unfilled assignment
    draft = {**DRAFT, "comparisons": [{"metric": main, "is_main_metric": True}]}
    planned = gw.call("plan_draft", {"draft": draft, "project": project})
    assert "error" not in planned, planned
    yaml_text = planned["draft"]["yaml"]
    assert f"name: {NEW_EXP}" in yaml_text

    # 3. propose it: a pull request, and nothing served moves yet
    proposal = {
        "yaml": yaml_text,
        "assignment_query_file": "sql/example_assignment.sql",
        "project": project,
    }
    reader_try = gw.call("propose_experiment_create", proposal, who=READER)
    assert "needs the analyst role" in reader_try.get("error", ""), reader_try
    proposed = gw.call("propose_experiment_create", proposal)
    assert "error" not in proposed, proposed
    assert proposed["mode"] == "pr" and proposed["applied"] is False
    assert not (served / project / "experiments" / f"{NEW_EXP}.yml").exists()
    unknown = gw.call("get_experiment", {"name": NEW_EXP, "project": project})
    assert "unknown experiment" in unknown["error"]

    # 4. the repository merges it
    files = fake.merge(proposed["number"])
    _push_merge(platform["author"], files)

    # 5. the served checkout follows
    refreshed = gw.call("refresh_project", {"project": project})
    assert "error" not in refreshed, refreshed
    assert (served / project / "experiments" / f"{NEW_EXP}.yml").exists()
    described = gw.call("get_experiment", {"name": NEW_EXP, "project": project})
    assert "error" not in described, described
    assert gw.call("get_readout", {"name": NEW_EXP, "project": project})["readout"] is None

    # 6. run it — a real `abk run` child against the same warehouse
    denied = gw.call("run_experiment", {"name": NEW_EXP, "project": project}, who=READER)
    assert "needs the analyst role" in denied.get("error", ""), denied
    started = gw.call("run_experiment", {"name": NEW_EXP, "project": project})
    assert "error" not in started, started
    job = _wait_job(gw, started["job_id"], project)
    assert job["status"] == "done", job
    # the CLI's own `::abk-result::` line, parsed strictly: a run that computed
    # (not "Nothing selected.", not `locked`)
    assert job["outcome"] == "completed", job
    assert [r["experiment"] for r in job["results"]] == [NEW_EXP], job

    # 7. the readout — and it is the one a terminal bakes
    readout = gw.call("get_readout", {"name": NEW_EXP, "project": project})["readout"]
    assert readout is not None and readout["verdicts"]
    expected = report_verdicts(served / project, NEW_EXP, platform["root"] / "pm-report.html")
    assert _verdicts_of_readout(readout) == expected

    platform["spy"].assert_clean()

"""APP-6, the ``pr`` half — proposals as pull requests, against a fake GitHub.

The fake is a real HTTP server in a thread, speaking the REST subset
:class:`abkit.control.forge.GitHubStore` uses, over an in-memory repository
seeded from the served checkout. The project sits in a SUBDIRECTORY of its
repository, so the path mapping is exercised, not assumed.

- a change is validated at both levels, then lands on its own branch as a pull
  request naming the person; nothing served moves until it is merged, and
  after the merge ``refresh_project`` serves it;
- a create and a two-step delete become pull requests too;
- nothing reaches GitHub when validation, the digest or the role refuses;
- a failure after the branch exists deletes the branch;
- ``list_proposals`` lists this project's pull requests only, paginated.

The run against a real repository with the bot's token is the one DoD item
that waits for the bot account (m17 §6 Q4).
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import re
import shutil
import sys
import threading
import warnings
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

pytest.importorskip("mcp")

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from starlette.testclient import TestClient  # noqa: E402

import abkit.config.profile as profile_mod  # noqa: E402
from abkit.cli.main import cli  # noqa: E402
from abkit.serve.app import build_app  # noqa: E402
from abkit.serve.errors import ServeError  # noqa: E402
from abkit.serve.projects import build_refresher, enable_writes, open_projects  # noqa: E402
from abkit.serve.settings import ServeSettings  # noqa: E402
from abkit.tuning.config_files import text_digest  # noqa: E402
from tests.e2e.test_first_run import SeedMirrorWarehouse  # noqa: E402
from tests.serve.test_proposals import git  # noqa: E402
from tests.serve.test_writes import (  # noqa: E402
    ADMIN,
    ANALYST,
    CONFIRM,
    EXP,
    MCP_TOKEN,
    READER,
    STUB,
    audit_rows,
    call,
    runner,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

REPO = "acme/analytics-configs"
TOKEN = "bot-token-" + "z" * 20
EXP_PATH = f"demo/experiments/{EXP}.yml"


def _sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324


class FakeGitHub:
    """An in-memory repository behind GitHub's REST shapes (the subset abkit uses)."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.branches: dict[str, dict[str, bytes]] = {"main": dict(files)}
        self.messages: dict[str, list[str]] = {}
        self.pulls: list[dict] = []
        self.calls: list[tuple[str, str]] = []
        self.fail: dict[tuple[str, str], int] = {}
        self.redirect_to: str | None = None
        self.lock = threading.Lock()

    def head(self, branch: str) -> str:
        snapshot = sorted(self.branches[branch].items())
        return hashlib.sha1(repr(snapshot).encode()).hexdigest()  # noqa: S324

    def merge(self, number: int) -> dict[str, bytes]:
        pull = next(p for p in self.pulls if p["number"] == number)
        self.branches[pull["base"]["ref"]] = dict(self.branches[pull["head"]["ref"]])
        pull["state"] = "closed"
        return self.branches[pull["base"]["ref"]]

    def open_pull(self, ref: str, repo: str = REPO) -> None:
        """A pull request abkit did not open (another tool, a fork)."""
        self.pulls.append(
            {
                "number": len(self.pulls) + 1,
                "state": "open",
                "title": ref,
                "html_url": f"https://gh/{REPO}/pull/{len(self.pulls) + 1}",
                "head": {"ref": ref, "repo": {"full_name": repo}},
                "base": {"ref": "main"},
                "created_at": "2026-12-03T00:00:00Z",
                "draft": False,
            }
        )

    def handle(self, method: str, path: str, query: dict, body: dict | None):  # noqa: PLR0911
        prefix = f"/repos/{REPO}"
        if not path.startswith(prefix):
            return 404, {"message": "Not Found"}
        rest = path[len(prefix) :]
        injected = self.fail.get((method, rest.split("/")[1] if "/" in rest else ""))
        if injected:
            return injected, {"message": "Injected failure"}
        if self.redirect_to is not None:
            return 302, {"Location": self.redirect_to}
        if method == "GET" and rest == "":
            return 200, {"default_branch": "main", "full_name": REPO}
        if rest.startswith("/contents/"):
            file_path = unquote(rest[len("/contents/") :])
            if method == "GET":
                files = self.branches.get(query.get("ref", ["main"])[0])
                if files is None or file_path not in files:
                    return 404, {"message": "Not Found"}
                data = files[file_path]
                return 200, {
                    "type": "file",
                    "encoding": "base64",
                    "content": base64.b64encode(data).decode(),
                    "sha": _sha(data),
                }
            assert body is not None
            files = self.branches[body["branch"]]
            current = files.get(file_path)
            if current is not None and body.get("sha") != _sha(current):
                return 409, {"message": "sha does not match"}
            self.messages.setdefault(body["branch"], []).append(body["message"])
            if method == "DELETE":
                if current is None:
                    return 404, {"message": "Not Found"}
                del files[file_path]
                return 200, {"commit": {}}
            files[file_path] = base64.b64decode(body["content"])
            return (201 if current is None else 200), {"content": {"sha": _sha(files[file_path])}}
        if method == "GET" and rest.startswith("/git/ref/heads/"):
            branch = unquote(rest[len("/git/ref/heads/") :])
            if branch not in self.branches:
                return 404, {"message": "Not Found"}
            return 200, {"object": {"sha": self.head(branch)}}
        if method == "POST" and rest == "/git/refs":
            assert body is not None
            name = body["ref"].removeprefix("refs/heads/")
            if name in self.branches:
                return 422, {"message": "Reference already exists"}
            source = next(b for b in self.branches if self.head(b) == body["sha"])
            self.branches[name] = dict(self.branches[source])
            return 201, {"ref": body["ref"]}
        if method == "DELETE" and rest.startswith("/git/refs/heads/"):
            self.branches.pop(unquote(rest[len("/git/refs/heads/") :]), None)
            return 204, None
        if method == "POST" and rest == "/pulls":
            assert body is not None
            self.open_pull(body["head"])
            pull = self.pulls[-1]
            pull.update(title=body["title"], body=body["body"])
            return 201, pull
        if method == "GET" and rest == "/pulls":
            assert query["state"] == ["open"]
            open_ = [p for p in reversed(self.pulls) if p["state"] == "open"]
            if "head" in query:
                owner, _, ref = query["head"][0].partition(":")
                assert owner == REPO.split("/")[0]
                return 200, [p for p in open_ if p["head"]["ref"] == ref]
            assert query["direction"] == ["desc"]
            page, per = int(query["page"][0]), int(query["per_page"][0])
            return 200, open_[(page - 1) * per : page * per]
        return 404, {"message": f"no route {method} {rest}"}


def _serve(fake: FakeGitHub) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            url = urlsplit(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                status, payload = 401, {"message": "Bad credentials"}
            else:
                with fake.lock:
                    fake.calls.append((self.command, url.path))
                    status, payload = fake.handle(self.command, url.path, parse_qs(url.query), body)
            data = b"" if payload is None else json.dumps(payload).encode()
            self.send_response(status)
            if status == 302:
                self.send_header("Location", payload["Location"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_DELETE = _answer

        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def world(tmp_path, monkeypatch):
    """``origin.git`` holds ``demo/`` (the project) in a subdirectory; ``served``
    is the checkout abk serve reads, ``author`` where a merge is pushed from."""
    seed = tmp_path / "seed"
    seed.mkdir()
    monkeypatch.chdir(seed)
    assert runner.invoke(cli, ["init", "demo"]).exit_code == 0
    git(seed, "init", "-q", "-b", "main")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(tmp_path, "clone", "-q", "--bare", str(seed), "origin.git")
    git(tmp_path, "clone", "-q", "origin.git", "served")
    git(tmp_path, "clone", "-q", "origin.git", "author")
    files = {
        name: (seed / name).read_bytes()
        for name in git(seed, "ls-files").splitlines()
        if name.startswith("demo/")
    }
    fake = FakeGitHub(files)
    http = _serve(fake)
    project = tmp_path / "served" / "demo"
    monkeypatch.chdir(project)
    warehouse = SeedMirrorWarehouse()
    monkeypatch.setattr(profile_mod.ProfileConfig, "create_manager", lambda self, **kw: warehouse)
    import abkit.pipeline.driver as driver_mod

    monkeypatch.setattr(driver_mod, "now_utc_naive", lambda: datetime(2024, 8, 1))
    monkeypatch.setenv("ABK_SERVE_ANALYSTS", ANALYST)
    monkeypatch.setenv("ABK_SERVE_ADMINS", ADMIN)
    stub = tmp_path / "stub.py"
    stub.write_text(STUB)
    settings = ServeSettings(
        projects=(project,),
        mcp_token=MCP_TOKEN,
        mcp_identity_header="X-Identity",
        confirm_secret=CONFIRM,
        enable_writes=True,
        config_writes="pr",
        git_repo=REPO,
        git_api_url=f"http://127.0.0.1:{http.server_address[1]}",
        git_token=TOKEN,
        replicas=3,  # pr mode serves any number of replicas
        tool_timeout=20.0,
    )
    registry = open_projects(settings)
    refresher = build_refresher(registry, settings, lambda _l: None)
    writes = enable_writes(registry, settings, lambda _l: None, refresher=refresher)
    writes = dataclasses.replace(writes, prefix=(sys.executable, str(stub)))
    client = TestClient(
        build_app(registry, settings, log=lambda _l: None, writes=writes, refresher=refresher)
    )
    client.__enter__()
    yield dataclasses.make_dataclass(
        "World", ["client", "fake", "warehouse", "project", "author", "writes"]
    )(client, fake, warehouse, project, tmp_path / "author", writes)
    client.__exit__(None, None, None)
    http.shutdown()


def _source(world) -> dict:
    reply = call(world.client, "get_experiment_source", {"name": EXP}, who=ANALYST)
    assert "error" not in reply, reply
    return reply


def _push_merge(world, files: dict[str, bytes]) -> None:
    """What the repository's merge button does to ``origin``."""
    for name in list(git(world.author, "ls-files").splitlines()):
        if name.startswith("demo/") and name not in files:
            git(world.author, "rm", "-q", name)
    for name, data in files.items():
        target = world.author / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    git(world.author, "add", "-A")
    git(world.author, "commit", "-q", "-m", "merge")
    git(world.author, "push", "-q", "origin", "main")


def _writes_to_github(world) -> list[tuple[str, str]]:
    return [c for c in world.fake.calls if c[0] != "GET"]


# ── a change ────────────────────────────────────────────────────────────────


def test_a_change_is_a_pull_request_and_is_served_only_after_the_merge(world):
    src = _source(world)
    assert src["mode"] == "pr" and src["path"] == f"experiments/{EXP}.yml"
    served_before = (world.project / "experiments" / f"{EXP}.yml").read_text()
    assert src["digest"] == text_digest(served_before)  # read from the default branch
    new = src["yaml"] + "# reviewed\n"

    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": new, "base_digest": src["digest"]},
        who=ANALYST,
    )
    assert reply["mode"] == "pr" and reply["applied"] is False, reply
    assert re.fullmatch(rf"abk/demo/update-{EXP}-[0-9a-f]{{12}}", reply["branch"])
    assert reply["url"] == f"https://gh/{REPO}/pull/{reply['number']}"
    branch = world.fake.branches[reply["branch"]]
    assert branch[EXP_PATH].decode() == new  # the project's place in the repository
    assert world.fake.branches["main"][EXP_PATH].decode() == served_before
    pull = world.fake.pulls[-1]
    assert ANALYST in pull["body"] and "Nothing runs until" in pull["body"]
    assert f"Requested-by: {ANALYST} (via mcp)" in world.fake.messages[reply["branch"]][0]
    # nothing served moved
    assert (world.project / "experiments" / f"{EXP}.yml").read_text() == served_before
    # the same change again (a retry after a timeout) meets its own pull request
    again = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": new, "base_digest": src["digest"]},
        who=ANALYST,
    )
    assert again["error"].endswith(f"already proposed: {reply['url']}"), again
    assert len(world.fake.pulls) == 1 and reply["branch"] in world.fake.branches
    row = [r for r in audit_rows(world.warehouse) if r["action"] == "propose_experiment_change"]
    assert [r["outcome"] for r in row] == ["ok", "refused"]  # the retry is on record too
    assert json.loads(row[0]["detail"])["pull_request"] == reply["url"]

    _push_merge(world, world.fake.merge(reply["number"]))
    refreshed = call(world.client, "refresh_project", {}, who=ANALYST)
    assert refreshed["moved"] is True, refreshed
    assert (world.project / "experiments" / f"{EXP}.yml").read_text() == new
    assert _source(world)["digest"] == text_digest(new)


def test_nothing_reaches_github_when_the_change_is_refused(world):
    src = _source(world)
    broken = src["yaml"].replace("example_signup_cr", "no_such_metric")
    assert broken != src["yaml"]
    cases = [
        ({"name": EXP, "yaml": broken, "base_digest": src["digest"]}, ANALYST, "not valid for"),
        ({"name": EXP, "yaml": src["yaml"] + "#x\n", "base_digest": "0" * 64}, ANALYST, "changed"),
        ({"name": EXP, "yaml": src["yaml"] + "#x\n", "base_digest": src["digest"]}, READER, "role"),
    ]
    for args, who, needle in cases:
        reply = call(world.client, "propose_experiment_change", args, who=who)
        assert needle in reply.get("error", ""), reply
    assert _writes_to_github(world) == []


def test_a_change_to_a_file_that_moved_on_the_default_branch_is_refused(world):
    src = _source(world)
    world.fake.branches["main"][EXP_PATH] += b"# merged elsewhere\n"
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": src["yaml"] + "#x\n", "base_digest": src["digest"]},
        who=ANALYST,
    )
    assert "changed in the default branch" in reply["error"]
    assert _writes_to_github(world) == []


@pytest.mark.parametrize(
    ("step", "status", "needle"),
    [
        (("POST", "pulls"), 422, "GitHub POST /pulls → 422 Injected failure"),
        # the default branch moved between the read and the commit
        (("PUT", "contents"), 409, "changed on main while the change was being proposed"),
    ],
)
def test_a_failure_after_the_branch_exists_deletes_the_branch(world, step, status, needle):
    src = _source(world)
    world.fake.fail[step] = status
    reply = call(
        world.client,
        "propose_experiment_change",
        {"name": EXP, "yaml": src["yaml"] + "#x\n", "base_digest": src["digest"]},
        who=ANALYST,
    )
    assert needle in reply["error"], reply
    assert any(m == "POST" and p.endswith("/git/refs") for m, p in world.fake.calls)
    assert set(world.fake.branches) == {"main"}  # the branch it made is gone again
    rows = [r for r in audit_rows(world.warehouse) if r["action"] == "propose_experiment_change"]
    assert [r["outcome"] for r in rows] == ["refused"]


def test_the_token_never_follows_a_redirect(world):
    seen: list[str | None] = []

    class Trap(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args) -> None:
            pass

    trap = ThreadingHTTPServer(("127.0.0.1", 0), Trap)
    threading.Thread(target=trap.serve_forever, daemon=True).start()
    try:
        world.fake.redirect_to = f"http://127.0.0.1:{trap.server_address[1]}/steal"
        reply = call(world.client, "get_experiment_source", {"name": EXP}, who=ANALYST)
        assert "302" in reply["error"], reply
        assert seen == []
    finally:
        trap.shutdown()


def test_bad_credentials_name_the_token_and_never_echo_it(world, monkeypatch):
    store = world.writes.config_store
    monkeypatch.setattr(store, "_token", "wrong")
    reply = call(world.client, "get_experiment_source", {"name": EXP}, who=ANALYST)
    assert "401 Bad credentials" in reply["error"] and "ABK_SERVE_GIT_TOKEN" in reply["error"]
    assert "wrong" not in reply["error"] and TOKEN not in reply["error"]


# ── a create and a delete ───────────────────────────────────────────────────


def test_a_create_and_a_delete_are_pull_requests(world):
    src = _source(world)
    created = src["yaml"].replace(f"name: {EXP}", "name: second_test", 1)
    assert created != src["yaml"]
    reply = call(
        world.client, "propose_experiment_create", {"yaml": created, "folder": "q4"}, who=ANALYST
    )
    assert reply["applied"] is False and reply["path"] == "experiments/q4/second_test.yml"
    assert world.fake.branches[reply["branch"]]["demo/experiments/q4/second_test.yml"]
    assert not (world.project / "experiments" / "q4").exists()

    for folder in ("x` Fixes #1", "a\nb", "-x"):
        bad = call(
            world.client,
            "propose_experiment_create",
            {"yaml": created, "folder": folder},
            who=ANALYST,
        )
        assert "each part must be letters" in bad["error"], (folder, bad)

    again = call(world.client, "propose_experiment_create", {"yaml": src["yaml"]}, who=ANALYST)
    assert "already used" in again["error"]  # the name, checked over the project

    # merged on the default branch, not yet in this checkout: still refused
    world.fake.branches["main"]["demo/experiments/third_test.yml"] = b"name: x\n"
    third = src["yaml"].replace(f"name: {EXP}", "name: third_test", 1)
    before = set(world.fake.branches)
    late = call(world.client, "propose_experiment_create", {"yaml": third}, who=ANALYST)
    assert "already exists on main" in late["error"] and set(world.fake.branches) == before

    preview = call(world.client, "preview_delete_experiment", {"name": EXP}, who=ADMIN)
    assert preview["mode"] == "pr" and "pull request" in preview["note"]
    gone = call(
        world.client,
        "propose_experiment_delete",
        {"name": EXP, "confirm_token": preview["confirm_token"]},
        who=ADMIN,
    )
    assert gone["applied"] is False and EXP_PATH not in world.fake.branches[gone["branch"]]
    assert gone["branch"].startswith(f"abk/demo/delete-{EXP}-")
    assert (world.project / "experiments" / f"{EXP}.yml").exists()


# ── listing ─────────────────────────────────────────────────────────────────


def test_list_proposals_is_this_projects_own_paginated(world):
    for ref in ("abk/demo/update-a-1", "abk/other/update-b-2", "abk/demo/update-c-3"):
        world.fake.open_pull(ref)
    world.fake.open_pull("abk/demo/update-d-4", repo="someone/fork")
    world.fake.open_pull("feature/unrelated")
    world.fake.open_pull("abk/demo/update-e-5", repo=REPO.upper())  # GitHub's own case

    first = call(world.client, "list_proposals", {"limit": 2}, who=ANALYST)
    assert [p["branch"] for p in first["proposals"]] == [
        "abk/demo/update-e-5",
        "abk/demo/update-c-3",
    ]
    assert first["next_cursor"] is not None
    rest = call(
        world.client, "list_proposals", {"limit": 2, "cursor": first["next_cursor"]}, who=ANALYST
    )
    assert [p["branch"] for p in rest["proposals"]] == ["abk/demo/update-a-1"]
    assert rest["next_cursor"] is None


# ── the switches ────────────────────────────────────────────────────────────


def test_a_project_outside_a_checkout_cannot_serve_pr_mode(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["init", "loose"]).exit_code == 0
    monkeypatch.setattr(
        profile_mod.ProfileConfig, "create_manager", lambda self, **kw: SeedMirrorWarehouse()
    )
    monkeypatch.setenv("ABK_SERVE_ANALYSTS", ANALYST)
    settings = ServeSettings(
        projects=(tmp_path / "loose",),
        mcp_token=MCP_TOKEN,
        mcp_identity_header="X-Identity",
        confirm_secret=CONFIRM,
        enable_writes=True,
        config_writes="pr",
        git_repo=REPO,
        git_token=TOKEN,
    )
    registry = open_projects(settings)
    with pytest.raises(ServeError, match="not in a git checkout"):
        enable_writes(registry, settings, lambda _l: None)


def test_the_git_token_never_reaches_a_job(monkeypatch):
    from abkit.control.commands import subprocess_env
    from abkit.control.forge import TOKEN_ENV

    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    env = subprocess_env()
    assert TOKEN_ENV not in env and TOKEN not in env.values()

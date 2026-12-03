"""``pr`` mode: experiment changes become pull requests (m17 D6, APP-6).

:class:`GitHubStore` is a :class:`~abkit.control.proposals.ConfigStore` over the
GitHub REST API alone — no clone, no ``git`` binary, no working copy — so every
replica can serve it (``--config-writes local`` cannot: D15). A bot account's
token (``ABK_SERVE_GIT_TOKEN``, environment only) does the writing, and for every
change the store:

1. validates the new YAML at BOTH levels against the served checkout (the
   project and metric library a run will use), never forced — "it was
   proposed" means "it would have saved";
2. reads the file on the default branch, the source of truth a merge lands on,
   and refuses when it moved since the caller read it (the digest);
3. creates ``abk/<project>/<kind>-<experiment>-<hex12>`` from the default
   branch's head and commits the change there, with a ``Requested-by:``
   trailer naming the person;
4. opens a pull request saying who asked, through which door, and that nothing
   runs until a person merges it — after which ``refresh_project`` (or
   ``--checkout-refresh``) brings the served checkout up to date.

abkit never merges. A failure after the branch exists deletes the branch, so an
abandoned proposal leaves nothing behind. GitHub Enterprise Server works through
``--git-api-url``.

**Where a project lives in the repository** is read off the served checkout:
the project root's path relative to its work tree (one repository can hold
several projects). ``abk serve`` computes it at start-up and refuses a project
that is not in a checkout — a pull request with nowhere to land on the server is
a proposal nobody can run.

Transport is stdlib ``urllib``: the store needs eight REST calls, not a client.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

from abkit.control.errors import (
    ConflictError,
    ControlError,
    InvalidRequestError,
    NotFoundError,
    UnavailableError,
)

if TYPE_CHECKING:
    from abkit.control.actor import Actor
    from abkit.control.project import ProjectHandle
    from abkit.control.proposals import ConfigChange

#: The token's environment variable. ``ABK_SERVE_*``, so no job child sees it.
TOKEN_ENV = "ABK_SERVE_GIT_TOKEN"
BRANCH_PREFIX = "abk/"
_API_VERSION = "2022-11-28"
_TIMEOUT = 20.0
#: How many pages of open pull requests one ``list_proposals`` call reads at most
#: (100 each). A repository with more open ones than that is told so.
_MAX_PAGES = 10
_REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class ForgeError(UnavailableError):
    """GitHub refused or failed a request (auth, permissions, network): a 503.

    Not the caller's fault and not a conflict, so the door answers "try later /
    tell the operator" rather than "fix your input".
    """


def branch_part(value: str) -> str:
    """*value* as one component of a git ref (``git check-ref-format``)."""
    part = re.sub(r"[^A-Za-z0-9._-]+", "-", value)
    part = re.sub(r"\.{2,}", ".", part).strip("-.")
    if part.endswith(".lock"):
        part = part[: -len(".lock")]
    return part[:60] or "x"


def project_branch_prefix(project: str) -> str:
    return f"{BRANCH_PREFIX}{branch_part(project)}/"


class GitHubStore:
    """Experiment YAML on a GitHub repository; a change lands as a pull request."""

    mode = "pr"

    def __init__(
        self,
        *,
        repo: str,
        token: str,
        prefixes: dict[str, str],
        api_url: str = "https://api.github.com",
        base: str | None = None,
        log: Callable[[str], None] | None = None,
        timeout: float = _TIMEOUT,
    ) -> None:
        if not _REPO_RE.fullmatch(repo):
            raise InvalidRequestError(f"--git-repo must be OWNER/NAME, not {repo!r}")
        if not token:
            raise InvalidRequestError(f"pull-request mode needs {TOKEN_ENV}")
        self.repo = repo
        self._api = api_url.rstrip("/")
        self._token = token
        self._prefixes = {name: prefix.strip("/") for name, prefix in prefixes.items()}
        self._base = base
        self._log = log or (lambda _line: None)
        self._timeout = timeout

    # ── transport ───────────────────────────────────────────────────────────

    def _request(
        self,
        method: str,
        suffix: str,
        *,
        ok: tuple[int, ...],
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        url = f"{self._api}/repos/{self.repo}{suffix}"
        if params:
            url += "?" + urlencode(params)
        request = urllib.request.Request(  # noqa: S310 - the operator's API URL
            url,
            method=method,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": _API_VERSION,
                "User-Agent": "abkit-serve",
                **({} if body is None else {"Content-Type": "application/json"}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ForgeError(f"GitHub did not answer ({method} {suffix or '/'}): {reason}") from exc
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = None
        if status not in ok:
            detail = payload.get("message", "") if isinstance(payload, dict) else ""
            hint = (
                f" — check {TOKEN_ENV} and the bot's access to {self.repo}"
                if status in (401, 403, 404)
                else ""
            )
            raise ForgeError(f"GitHub {method} {suffix or '/'} → {status} {detail}".rstrip() + hint)
        return status, payload

    def base_branch(self) -> str:
        if self._base is None:
            _status, body = self._request("GET", "", ok=(200,))
            self._base = str(body["default_branch"])
        return self._base

    def repo_path(self, handle: ProjectHandle, path: str) -> str:
        """The repository path of a project-relative *path*."""
        try:
            prefix = self._prefixes[handle.name]
        except KeyError:
            raise ControlError(f"project {handle.name} has no place in {self.repo}") from None
        return str(PurePosixPath(prefix) / path) if prefix else path

    def _file(self, repo_path: str, ref: str) -> tuple[str, str] | None:
        """``(text, blob sha)`` of *repo_path* on *ref*; ``None`` when absent or
        not a regular file."""
        status, body = self._request(
            "GET", f"/contents/{quote(repo_path)}", ok=(200, 404), params={"ref": ref}
        )
        if status == 404 or not isinstance(body, dict) or body.get("type") != "file":
            return None
        if body.get("encoding") != "base64":
            # over 1 MB GitHub sends no content; a proposal carries at most 512 kB
            raise ForgeError(f"{repo_path} is too large to read through the GitHub API")
        raw = base64.b64decode(body.get("content") or "")
        return raw.decode("utf-8", errors="replace"), str(body["sha"])

    # ── ConfigStore ─────────────────────────────────────────────────────────

    def read(self, handle: ProjectHandle, path: str) -> str | None:
        found = self._file(self.repo_path(handle, path), self.base_branch())
        return None if found is None else found[0]

    def exists(self, handle: ProjectHandle, path: str) -> bool:
        return self.read(handle, path) is not None

    def submit(
        self, handle: ProjectHandle, change: ConfigChange, actor: Actor, audit: dict[str, Any]
    ) -> dict[str, Any]:
        from abkit.control.serialize import relative
        from abkit.tuning import config_files

        warnings: tuple[str, ...] = ()
        path = change.path
        if change.kind != "delete":
            assert change.text is not None
            try:
                _config, target, warnings = config_files.check_experiment_text(
                    project_root=handle.project_root,
                    project=handle.project,
                    text=change.text,
                    path=None if change.kind == "create" else handle.project_root / path,
                    folder=change.folder,
                )
            except ValueError as exc:
                raise InvalidRequestError(str(exc)) from exc
            path = relative(target, handle.project_root)

        base = self.base_branch()
        repo_path = self.repo_path(handle, path)
        current = self._file(repo_path, base)
        if change.kind == "create":
            if current is not None:
                raise ConflictError(f"{path} already exists on {base}")
        elif current is None:
            raise NotFoundError(f"{path} is no longer on {base}")
        elif config_files.text_digest(current[0]) != change.base_digest:
            raise ConflictError(
                f"{path} changed on {base} while the change was prepared; nothing was "
                "proposed — read it again and redo the change"
            )

        _status, ref = self._request("GET", f"/git/ref/heads/{quote(base)}", ok=(200,))
        branch = (
            f"{project_branch_prefix(handle.name)}{change.kind}-"
            f"{branch_part(change.experiment)}-{secrets.token_hex(6)}"
        )
        self._request(
            "POST",
            "/git/refs",
            ok=(201,),
            body={"ref": f"refs/heads/{branch}", "sha": ref["object"]["sha"]},
        )
        try:
            message = _commit_message(handle, change, actor)
            if change.kind == "delete":
                assert current is not None
                self._request(
                    "DELETE",
                    f"/contents/{quote(repo_path)}",
                    ok=(200,),
                    body={"message": message, "sha": current[1], "branch": branch},
                )
            else:
                assert change.text is not None
                put: dict[str, Any] = {
                    "message": message,
                    "content": base64.b64encode(change.text.encode("utf-8")).decode("ascii"),
                    "branch": branch,
                }
                if current is not None:
                    put["sha"] = current[1]
                self._request("PUT", f"/contents/{quote(repo_path)}", ok=(200, 201), body=put)
            _status, pull = self._request(
                "POST",
                "/pulls",
                ok=(201,),
                body={
                    "title": f"abkit: {change.summary}",
                    "head": branch,
                    "base": base,
                    "body": _pr_body(handle, change, actor, repo_path, warnings),
                },
            )
        except BaseException:
            self._delete_branch(branch)
            raise
        url = pull.get("html_url")
        audit.update(pull_request=url, branch=branch)
        self._log(f"  [serve] proposal {url} ({change.summary}) by {actor.display}")
        return {
            "mode": "pr",
            "applied": False,
            "summary": change.summary,
            "name": change.renamed_to or change.experiment,
            "path": path,
            "url": url,
            "number": pull.get("number"),
            "branch": branch,
            "base": base,
            "warnings": list(warnings),
            "note": (
                "Nothing runs until a person merges the pull request. After the merge, "
                "refresh_project brings this server's checkout up to date."
            ),
        }

    def list_proposals(self, handle: ProjectHandle, limit: int, cursor: str | None) -> dict:
        """This project's open pull requests (branches ``abk/<project>/…``), newest
        first; *cursor* is the number of the last one already returned."""
        below: int | None = None
        if cursor is not None:
            if not cursor.isdigit():
                raise InvalidRequestError("cursor must be the next_cursor of a previous page")
            below = int(cursor)
        prefix = project_branch_prefix(handle.name)
        found: list[dict[str, Any]] = []
        exhausted = False
        for page in range(1, _MAX_PAGES + 1):
            _status, pulls = self._request(
                "GET",
                "/pulls",
                ok=(200,),
                params={
                    "state": "open",
                    "base": self.base_branch(),
                    "sort": "created",
                    "direction": "desc",
                    "per_page": 100,
                    "page": page,
                },
            )
            for pull in pulls or []:
                head = pull.get("head") or {}
                number = pull.get("number")
                if not isinstance(number, int) or (below is not None and number >= below):
                    continue
                # a fork's branch can carry the same name; only the bot's count
                if (head.get("repo") or {}).get("full_name") != self.repo:
                    continue
                if not str(head.get("ref", "")).startswith(prefix):
                    continue
                found.append(
                    {
                        "number": number,
                        "title": pull.get("title"),
                        "url": pull.get("html_url"),
                        "branch": head.get("ref"),
                        "created_at": pull.get("created_at"),
                        "draft": bool(pull.get("draft")),
                    }
                )
            if len(found) > limit:
                break
            if len(pulls or []) < 100:
                exhausted = True
                break
        page_items = found[:limit]
        more = len(found) > limit
        reply: dict[str, Any] = {
            "mode": "pr",
            "proposals": page_items,
            "next_cursor": str(page_items[-1]["number"]) if more else None,
        }
        if not more and not exhausted:
            reply["note"] = (
                f"only the newest {_MAX_PAGES * 100} open pull requests of {self.repo} "
                "were read; older proposals are not listed"
            )
        return reply

    def _delete_branch(self, branch: str) -> None:
        try:
            self._request("DELETE", f"/git/refs/heads/{quote(branch)}", ok=(204, 404, 422))
        except Exception:  # noqa: BLE001 - cleanup must not mask the failure it follows
            self._log(f"  [serve] could not delete the abandoned branch {branch}")


def _requester(actor: Actor) -> str:
    return f"{actor.identity or 'anonymous'} (via {actor.via})"


def _commit_message(handle: ProjectHandle, change: ConfigChange, actor: Actor) -> str:
    return (
        f"abkit: {change.summary}\n\n"
        f"Proposed through abk serve for project {handle.name}.\n\n"
        f"Requested-by: {_requester(actor)}\n"
    )


def _pr_body(
    handle: ProjectHandle,
    change: ConfigChange,
    actor: Actor,
    repo_path: str,
    warnings: tuple[str, ...],
) -> str:
    verb = {"update": "Changes", "create": "Creates", "delete": "Deletes"}[change.kind]
    lines = [
        f"{verb} `{repo_path}` (project `{handle.name}`): {change.summary}.",
        "",
        f"- **Requested by:** {_requester(actor)}, through abkit's hosted server (`abk serve`).",
    ]
    if change.kind == "delete":
        lines.append(
            "- The experiment's rows in the `_ab_*` tables stay until "
            "`abk clean --orphaned-experiments` prunes them."
        )
    else:
        lines.append(
            "- **Validated** before this pull request was opened, at both levels, "
            "against the project as the server had it: the experiment config and the "
            "checks `abk run --steps validate` makes."
        )
    if change.renamed_to is not None:
        lines.append(
            f"- **Renames** the experiment to `{change.renamed_to}`: its persisted rows "
            "stay under the old name, so the new name starts with no history."
        )
    for warning in warnings:
        lines.append(f"- Warning: {warning}")
    lines += [
        "",
        "Nothing runs until this pull request is merged. Review it like any other "
        "config change; the repository's own checks decide.",
        "",
        "_Opened by a bot on the requester's behalf._",
    ]
    return "\n".join(lines)


__all__ = ["BRANCH_PREFIX", "TOKEN_ENV", "ForgeError", "GitHubStore", "branch_part"]

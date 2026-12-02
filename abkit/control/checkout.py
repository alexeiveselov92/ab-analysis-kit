"""Keep a served checkout current: fast-forward only, then re-resolve (m17 D15).

A hosted server reads its projects from a git checkout. Once config changes
land as merged proposals, a checkout that is never refreshed keeps serving the
YAML it booted with, so "propose → merge → run" would run the OLD config. Two
callers keep it current:

- ``abk serve --checkout-refresh <interval>`` — :class:`CheckoutRefresher`'s
  background loop;
- the analyst-callable ``refresh_project`` write, after a proposal merged.

**Fast-forward only.** ``git fetch`` then ``git merge --ff-only @{u}``: the
checkout follows its upstream and never creates a commit. A checkout that has
diverged, or whose uncommitted edits (a ``local``-mode proposal's file) collide
with the incoming change, is refused by git, and the refusal is reported — the
previous selection stays served. Nothing here resets, stashes or discards.

**Then re-resolve.** Every served project inside the same repository is
reloaded through ``ProjectHandle.reload`` (the UI-1 discipline): it never
raises, so a merged YAML that no longer parses keeps the previous selection and
rides back as a warning.

**Not under a running job.** A job reads the project's SQL files while it runs;
a merge under it would hand one run two versions of a metric. A refresh is
refused (``refresh_project``) or skipped (the loop) while this replica runs a
job in any project of the repository. Other replicas read their own checkouts.

**Serialized.** One lock per repository, so two refreshes never race git's own
``index.lock``; and the repository's projects' ``editor_lock`` are held across
merge + reload, so a ``local``-mode write cannot land between them.

No credential is ever prompted for (``GIT_TERMINAL_PROMPT=0``, ssh in batch
mode), and git's own output is quoted only with any ``user:password@`` in a URL
masked — a fetch error prints the remote, and a token can live in it.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from abkit.control.errors import ConflictError, NotReadyError, UnavailableError

if TYPE_CHECKING:
    from abkit.control.project import ProjectHandle
    from abkit.control.registry import ProjectRegistry

#: The shortest --checkout-refresh interval: a fetch is a network round trip,
#: and a loop tighter than this only adds load to the remote.
MIN_INTERVAL_SECONDS = 10.0
#: git's own budget for one command; a refresh is at most three of them.
DEFAULT_GIT_TIMEOUT = 60.0
_MAX_GIT_OUTPUT = 600
_USERINFO_RE = re.compile(r"(://)[^/\s@]+@")


class GitError(Exception):
    """A git command failed; the message is git's own output, credentials masked.

    *transient* separates "git could not do it now" (no network, a timeout, git
    missing — retry later, a 503) from "git refused" (a diverged branch, a
    colliding local edit — a person has to act, a 409).
    """

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


def _mask(text: str) -> str:
    masked = _USERINFO_RE.sub(r"\1***@", text.strip())
    return masked if len(masked) <= _MAX_GIT_OUTPUT else masked[:_MAX_GIT_OUTPUT] + "…"


def git_env() -> dict[str, str]:
    """The child environment: no ``ABK_SERVE_*`` secret, and no prompt that could hang."""
    from abkit.control.commands import subprocess_env

    env = subprocess_env()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    return env


def _git(root: Path, *args: str, timeout: float) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - a fixed argv, no shell
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=git_env(),
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError as exc:
        raise GitError("git is not installed on this server", transient=True) from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {args[0]} did not finish within {timeout:g}s", transient=True) from exc
    if done.returncode != 0:
        raise GitError(_mask(done.stderr or done.stdout or f"git {args[0]} failed"))
    return done.stdout.strip()


def repository_root(project_root: Path, *, timeout: float = DEFAULT_GIT_TIMEOUT) -> Path | None:
    """The git work tree *project_root* lives in, or ``None`` when it is not one."""
    try:
        return Path(_git(project_root, "rev-parse", "--show-toplevel", timeout=timeout)).resolve()
    except GitError:
        return None


@dataclass(frozen=True)
class FastForward:
    """What one fetch + fast-forward did to a repository."""

    repository: Path
    upstream: str
    before: str
    after: str

    @property
    def moved(self) -> bool:
        return self.before != self.after


def fast_forward(repository: Path, *, timeout: float = DEFAULT_GIT_TIMEOUT) -> FastForward:
    """``git fetch`` + ``git merge --ff-only @{u}`` in *repository*.

    Raises :class:`GitError` with git's own reason: no upstream, a detached
    HEAD, a diverged branch, or uncommitted edits the incoming change touches.
    """
    deadline = time.monotonic() + timeout

    def left() -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GitError(f"the refresh did not finish within {timeout:g}s", transient=True)
        return remaining

    try:
        upstream = _git(
            repository, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", timeout=left()
        )
    except GitError as exc:
        raise GitError(
            "the checkout's branch tracks no upstream (or HEAD is detached) — a refresh "
            f"follows the branch's upstream, so set one: {exc}"
        ) from None
    before = _git(repository, "rev-parse", "HEAD", timeout=left())
    try:
        _git(repository, "fetch", "--quiet", "--no-tags", timeout=left())
    except GitError as exc:  # the remote, the network, a credential: not a person's edit
        raise GitError(f"git fetch failed: {exc}", transient=True) from None
    _git(repository, "merge", "--ff-only", "--quiet", "@{u}", timeout=left())
    after = _git(repository, "rev-parse", "HEAD", timeout=left())
    return FastForward(repository=repository, upstream=upstream, before=before, after=after)


def _running_jobs(handle: ProjectHandle) -> list[str]:
    return [
        f"{snap['kind']} {snap.get('experiment') or ''}".strip()
        for snap in handle.jobs.list_snapshots()
        if snap.get("status") == "running"
    ]


@dataclass
class CheckoutRefresher:
    """Refreshes the repositories a registry's projects live in (m17 D15).

    One per server. *log* gets one line per refresh that moved a repository or
    failed; a quiet, unchanged one logs nothing.
    """

    registry: ProjectRegistry
    log: Callable[[str], None]
    git_timeout: float = DEFAULT_GIT_TIMEOUT
    _repo_of: dict[str, Path | None] = field(default_factory=dict)
    _locks: dict[Path, threading.Lock] = field(default_factory=dict)
    _guard: threading.Lock = field(default_factory=threading.Lock)
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def repository_of(self, handle: ProjectHandle) -> Path | None:
        with self._guard:
            if handle.name not in self._repo_of:
                self._repo_of[handle.name] = repository_root(
                    handle.project_root, timeout=self.git_timeout
                )
            return self._repo_of[handle.name]

    def _lock_for(self, repository: Path) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(repository, threading.Lock())

    def _siblings(self, repository: Path) -> list[ProjectHandle]:
        return sorted(
            (h for h in self.registry.handles if self.repository_of(h) == repository),
            key=lambda h: h.name,
        )

    def refresh(self, handle: ProjectHandle, *, reload_always: bool = True) -> dict[str, Any]:
        """Fast-forward *handle*'s repository and reload every project in it.

        Raises :class:`NotReadyError` (not a checkout), :class:`ConflictError`
        (a job is running, or git refused the fast-forward) or
        :class:`UnavailableError` (git itself failed: the network, a timeout).
        """
        repository = self.repository_of(handle)
        if repository is None:
            raise NotReadyError(
                f"project {handle.name!r} is not in a git checkout — there is nothing to "
                "refresh from"
            )
        lock = self._lock_for(repository)
        if not lock.acquire(blocking=False):
            raise ConflictError("a refresh of this checkout is already running — retry in a moment")
        try:
            siblings = self._siblings(repository)
            busy = [f"{h.name}: {job}" for h in siblings for job in _running_jobs(h)]
            if busy:
                raise ConflictError(
                    "the checkout is not refreshed while a job reads it ("
                    + "; ".join(busy)
                    + ") — retry when it finishes"
                )
            return self._merge_and_reload(repository, siblings, reload_always)
        finally:
            lock.release()

    def _merge_and_reload(
        self, repository: Path, siblings: Sequence[ProjectHandle], reload_always: bool
    ) -> dict[str, Any]:
        held: list[threading.Lock] = []
        try:
            for sibling in siblings:  # sorted by name: one lock order everywhere
                sibling.editor_lock.acquire()
                held.append(sibling.editor_lock)
            try:
                result = fast_forward(repository, timeout=self.git_timeout)
            except GitError as exc:
                error = UnavailableError if exc.transient else ConflictError
                raise error(f"refresh failed, the previous config stays served: {exc}") from exc
            warnings: dict[str, list[str]] = {}
            if result.moved or reload_always:
                for sibling in siblings:
                    warnings[sibling.name] = sibling.reload()
        finally:
            for lock in reversed(held):
                lock.release()
        if result.moved:
            self.log(
                f"  [serve] refreshed {repository.name}: {result.before[:12]} → "
                f"{result.after[:12]} ({result.upstream}); reloaded "
                + ", ".join(h.name for h in siblings)
            )
        return {
            "upstream": result.upstream,
            "before": result.before,
            "after": result.after,
            "moved": result.moved,
            "projects": [h.name for h in siblings],
            "warnings": {name: w for name, w in warnings.items() if w},
        }

    # ── the --checkout-refresh loop ─────────────────────────────────────────

    def refresh_all(self) -> None:
        """One pass over every repository; failures are logged, never raised."""
        seen: set[Path] = set()
        for handle in sorted(self.registry.handles, key=lambda h: h.name):
            repository = self.repository_of(handle)
            if repository is None or repository in seen:
                continue
            seen.add(repository)
            try:
                self.refresh(handle, reload_always=False)
            except ConflictError as exc:
                self.log(f"  [serve] checkout refresh of {repository.name} skipped: {exc}")
            except Exception as exc:  # noqa: BLE001 - a loop must outlive one bad pass
                self.log(
                    f"  [serve] checkout refresh of {repository.name} failed: "
                    f"{type(exc).__name__}: {exc}"
                )

    def start(self, interval: float) -> None:
        """Run :meth:`refresh_all` every *interval* seconds until :meth:`stop`."""
        if interval < MIN_INTERVAL_SECONDS:
            raise ValueError(f"the refresh interval must be at least {MIN_INTERVAL_SECONDS:g}s")
        for handle in self.registry.handles:
            if self.repository_of(handle) is None:
                self.log(
                    f"  [serve] --checkout-refresh: project {handle.name!r} is not in a git "
                    "checkout and is never refreshed"
                )

        def loop() -> None:
            while not self._stop.wait(interval):
                self.refresh_all()

        self._thread = threading.Thread(target=loop, name="abk-checkout-refresh", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)


def parse_interval_seconds(raw: str) -> float:
    """``--checkout-refresh``'s value: ``N{s,m,h}`` or bare seconds."""
    text = raw.strip().lower()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([smh]?)", text)
    if match is None:
        raise ValueError(f"not an interval: {raw!r} (use e.g. 60s, 5m, 1h)")
    value = float(match.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[match.group(2)]
    if value < MIN_INTERVAL_SECONDS:
        raise ValueError(f"the refresh interval must be at least {MIN_INTERVAL_SECONDS:g}s")
    return value


__all__ = [
    "MIN_INTERVAL_SECONDS",
    "CheckoutRefresher",
    "FastForward",
    "GitError",
    "fast_forward",
    "git_env",
    "parse_interval_seconds",
    "repository_root",
]

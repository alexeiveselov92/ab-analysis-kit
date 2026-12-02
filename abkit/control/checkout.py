"""Keep a served checkout current: fast-forward only, then re-resolve (m17 D15).

A hosted server reads its projects from a git checkout. Once config changes
land as merged proposals, a checkout that is never refreshed keeps serving the
YAML it booted with, so "propose → merge → run" would run the OLD config. Two
callers keep it current:

- ``abk serve --checkout-refresh <interval>`` — :class:`CheckoutRefresher`'s
  background loop;
- the analyst-callable ``refresh_project`` write, after a proposal merged.

**Fast-forward only.** ``git fetch`` then ``git merge --ff-only @{u}``: the
checkout follows its upstream and never creates a commit. Nothing here resets,
stashes or discards. Refused, with the previous selection still served:
- a checkout that has diverged from its upstream;
- an uncommitted edit the incoming change would overwrite (git refuses it);
- an uncommitted DELETION of a file the incoming change touches. git does NOT
  refuse that one — a missing file counts as clean, so the merge would write
  it back and resurrect a ``local``-mode delete. It is checked here;
- an ``index.lock`` left by an interrupted git command (a person must look).

**Fetch outside, merge inside.** The network half runs with no lock but the
repository's own. The local half — the busy check, the merge, the reload — runs
under the repository's MERGE lock, which the hosted door's job spawns take too
(:meth:`CheckoutRefresher.spawn_guard`), so no job can start between "nothing
is running" and the merge: a job reads the project's SQL as it runs, and a
merge under it would hand one run two versions of a metric. Other replicas read
their own checkouts. Every project's ``editor_lock`` is held across merge +
reload as well, so a ``local``-mode write cannot land in between.

**The merge is never killed by a short timeout.** A SIGKILL mid-checkout
leaves ``index.lock`` and a half-written tree; it gets a generous floor of its
own instead of what the fetch left.

**Reload follows HEAD.** The selection is reloaded whenever HEAD differs from
the HEAD it was last loaded at — after a failed step too — so a merge that
landed before an error can never leave the served config behind the disk.

**Hardened invocation.** No credential prompt (``GIT_TERMINAL_PROMPT=0``; ssh in
batch mode unless the operator configured ssh), no repository hooks
(``core.hooksPath=/dev/null`` — a tracked hooks directory would otherwise run
merged code on the server), no ``ABK_SERVE_*`` secret in git's environment.
git's own output goes to the server log with any ``user:password@`` masked; a
caller sees it only where the door exposes errors.
"""

from __future__ import annotations

import contextlib
import re
import subprocess
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, NoReturn

from abkit.control.errors import ConflictError, NotReadyError, UnavailableError

if TYPE_CHECKING:
    from abkit.control.actor import Actor
    from abkit.control.project import ProjectHandle
    from abkit.control.registry import ProjectRegistry

#: The shortest --checkout-refresh interval: a fetch is a network round trip,
#: and a loop tighter than this only adds load to the remote.
MIN_INTERVAL_SECONDS = 10.0
#: git's budget for one network or bookkeeping command.
DEFAULT_GIT_TIMEOUT = 60.0
#: The merge's own floor: killing a checkout halfway is worse than waiting.
MERGE_TIMEOUT_FLOOR = 600.0
_MAX_GIT_OUTPUT = 600
_USERINFO_RE = re.compile(r"(://)[^/\s@]+@")
#: Every git call: no repository hooks may run on the server.
_HARDENING = ("-c", "core.hooksPath=/dev/null")


class GitError(Exception):
    """A git step failed.

    *transient* separates "git could not do it now" (no network, a timeout, git
    missing — retry later, a 503) from "git refused" (a diverged branch, a
    colliding local edit — a person has to act, a 409). *public* says the
    message is abkit's own wording; otherwise it is git's output (credentials
    masked), which can name the remote and server paths, and a door that does
    not expose errors shows a summary instead.
    """

    def __init__(self, message: str, *, transient: bool = False, public: bool = False) -> None:
        super().__init__(message)
        self.transient = transient
        self.public = public


def _mask(text: str) -> str:
    masked = _USERINFO_RE.sub(r"\1***@", text.strip())
    return masked if len(masked) <= _MAX_GIT_OUTPUT else masked[:_MAX_GIT_OUTPUT] + "…"


def git_env(*, ssh_configured: bool = False) -> dict[str, str]:
    """The child environment: no ``ABK_SERVE_*`` secret, and no prompt that could hang.

    ``GIT_SSH_COMMAND`` outranks ``core.sshCommand`` and ``GIT_SSH``, so batch
    mode is set only when the operator configured none of them: overriding a
    deploy-key ``core.sshCommand`` would make every fetch fail authentication.
    """
    from abkit.control.commands import subprocess_env

    env = subprocess_env()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if not ssh_configured and "GIT_SSH_COMMAND" not in env and "GIT_SSH" not in env:
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    return env


def _git(
    root: Path,
    *args: str,
    timeout: float,
    env: dict[str, str] | None = None,
    check: bool = True,
    strip: bool = True,
) -> str:
    """Run git; its stdout (stripped unless *strip* is false — NUL-separated
    output must keep a path's leading space). Bytes that are not UTF-8 (a path
    git does not quote under ``-z``) decode by ``surrogateescape``, so both
    sides of a comparison decode the same and nothing raises outside GitError.
    """
    try:
        done = subprocess.run(  # noqa: S603 - a fixed argv, no shell
            ["git", *_HARDENING, "-C", str(root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=timeout,
            env=env if env is not None else git_env(),
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError as exc:
        raise GitError("git is not installed on this server", transient=True, public=True) from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(
            f"git {args[0]} did not finish within {timeout:g}s", transient=True, public=True
        ) from exc
    if done.returncode != 0 and check:
        raise GitError(_mask(done.stderr or done.stdout or f"git {args[0]} failed"))
    if done.returncode != 0:
        return ""
    return done.stdout.strip() if strip else done.stdout


def _ssh_configured(repository: Path, timeout: float) -> bool:
    return bool(
        _git(repository, "config", "--get", "core.sshCommand", timeout=timeout, check=False)
    )


def repository_root(project_root: Path, *, timeout: float = DEFAULT_GIT_TIMEOUT) -> Path | None:
    """The git work tree *project_root* lives in; ``None`` when it is not in one.

    "Not in one" is decided by looking for ``.git`` up the tree, not by git's
    exit code: git also fails on a checkout it will not touch ("dubious
    ownership" when the image runs as another uid), and calling THAT "not a
    checkout" would hide the reason. Such a failure raises :class:`GitError`.
    """
    resolved = project_root.resolve()
    if not any((parent / ".git").exists() for parent in (resolved, *resolved.parents)):
        return None
    return Path(_git(resolved, "rev-parse", "--show-toplevel", timeout=timeout)).resolve()


def head_of(repository: Path, *, timeout: float = DEFAULT_GIT_TIMEOUT) -> str:
    return _git(repository, "rev-parse", "HEAD", timeout=timeout)


def fetch_upstream(repository: Path, *, timeout: float = DEFAULT_GIT_TIMEOUT) -> str:
    """``git fetch`` the branch's remote; return the upstream's name."""
    env = git_env(ssh_configured=_ssh_configured(repository, timeout))
    upstream = _git(
        repository,
        "rev-parse",
        "--abbrev-ref",
        "--symbolic-full-name",
        "@{u}",
        timeout=timeout,
        check=False,
        env=env,
    )
    if not upstream:
        raise GitError(
            "the checkout's branch tracks no upstream (or HEAD is detached) — a refresh "
            "follows the branch's upstream, so set one",
            public=True,
        )
    try:
        _git(repository, "fetch", "--quiet", "--no-tags", timeout=timeout, env=env)
    except GitError as exc:  # the remote, the network, a credential: not a person's edit
        raise GitError(f"git fetch failed: {exc}", transient=True) from None
    return upstream


def _resurrected(repository: Path, timeout: float) -> list[str]:
    """Files deleted here (uncommitted) that the incoming change would bring back.

    A path the incoming change ADDS or MODIFIES, or MOVES AWAY to a new path
    (rename detection on), or a file ADDED under a deleted file's name (a move
    that also rewrote it, below git's similarity threshold). A move that also
    RENAMES the file and rewrites it is not recognised — the named limit. A path the incoming change also
    DELETES is fine: that is the deletion arriving. NUL-separated on both
    sides, so quoting (``core.quotePath``) cannot make one side miss the other.
    """
    deleted = {
        p
        for p in _git(
            repository, "ls-files", "-z", "--deleted", timeout=timeout, strip=False
        ).split("\0")
        if p
    }
    if not deleted:
        return []
    fields = _git(
        repository,
        "diff",
        "-z",
        "--name-status",
        "-M",
        "HEAD",
        "@{u}",
        timeout=timeout,
        strip=False,
    ).split("\0")
    hits: set[str] = set()
    # A move that ALSO rewrites the file falls under git's similarity threshold
    # and reads as delete + add; an experiment file is named after its
    # experiment, so an added file with a deleted file's name counts as a move.
    deleted_names = {PurePosixPath(p).name: p for p in deleted}
    i = 0
    while i < len(fields) and fields[i]:
        status = fields[i]
        if status[0] in "RC":  # rename/copy: status, old path, new path
            old, _new = fields[i + 1], fields[i + 2]
            if old in deleted:
                hits.add(old)
            i += 3
            continue
        path = fields[i + 1]
        if status[0] != "D" and path in deleted:
            hits.add(path)
        elif status[0] == "A" and PurePosixPath(path).name in deleted_names:
            hits.add(deleted_names[PurePosixPath(path).name])
        i += 2
    return sorted(hits)


def merge_fast_forward(repository: Path, *, timeout: float = DEFAULT_GIT_TIMEOUT) -> None:
    """``git merge --ff-only @{u}``, after the checks git itself does not make."""
    lock_path = _git(repository, "rev-parse", "--git-path", "index.lock", timeout=timeout)
    if (repository / lock_path).exists():
        raise GitError(
            "an interrupted git command left index.lock in the checkout — a person must "
            "inspect it (git status) and remove the lock before it can be refreshed",
            public=True,
        )
    resurrected = _resurrected(repository, timeout)
    if resurrected:
        raise GitError(
            "the incoming change touches "
            + ", ".join(resurrected[:5])
            + (" …" if len(resurrected) > 5 else "")
            + ", deleted in this checkout and not committed — git would bring it back. "
            "Commit the deletion upstream, or restore the file, first",
            public=True,
        )
    _git(
        repository,
        "merge",
        "--ff-only",
        "--quiet",
        "@{u}",
        timeout=max(timeout, MERGE_TIMEOUT_FLOOR),
    )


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
    #: HEAD the served selection was last loaded at (a reload is owed until equal)
    _served_head: dict[Path, str] = field(default_factory=dict)
    _refresh_locks: dict[Path, threading.Lock] = field(default_factory=dict)
    _merge_locks: dict[Path, threading.Lock] = field(default_factory=dict)
    _guard: threading.Lock = field(default_factory=threading.Lock)
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def repository_of(self, handle: ProjectHandle) -> Path | None:
        """The handle's repository, resolved once (a definite answer is cached;
        a git failure is raised, and asked again next time)."""
        with self._guard:
            if handle.name in self._repo_of:
                return self._repo_of[handle.name]
        # git runs OUTSIDE the guard: a slow subprocess must not stall spawn_guard
        repository = repository_root(handle.project_root, timeout=self.git_timeout)
        head = None
        if repository is not None:
            with contextlib.suppress(GitError):
                head = head_of(repository, timeout=self.git_timeout)
        with self._guard:
            self._repo_of[handle.name] = repository
            if repository is not None and head is not None:
                # the selection was loaded from the tree as it stands now
                self._served_head.setdefault(repository, head)
        return repository

    def prime(self) -> None:
        """Resolve every project's repository now (at start-up): a sibling first
        seen only at refresh time would be missed by that refresh, and its HEAD
        would be recorded AFTER an outside change instead of before it."""
        for handle in self.registry.handles:
            with contextlib.suppress(GitError):
                self.repository_of(handle)

    def _locks(self, repository: Path) -> tuple[threading.Lock, threading.Lock]:
        with self._guard:
            return (
                self._refresh_locks.setdefault(repository, threading.Lock()),
                self._merge_locks.setdefault(repository, threading.Lock()),
            )

    def _siblings(self, repository: Path) -> list[ProjectHandle]:
        """EVERY served project in *repository*, resolved now if never asked."""

        def in_repository(handle: ProjectHandle) -> bool:
            try:
                return self.repository_of(handle) == repository
            except GitError:
                return False

        return sorted((h for h in self.registry.handles if in_repository(h)), key=lambda h: h.name)

    @contextlib.contextmanager
    def spawn_guard(self, handle: ProjectHandle) -> Iterator[None]:
        """Held by a job spawn: no merge can land between "idle?" and the spawn."""
        try:
            repository = self.repository_of(handle)
        except GitError:
            repository = None
        if repository is None:
            yield
            return
        _refresh, merge = self._locks(repository)
        if not merge.acquire(timeout=self.git_timeout):
            raise ConflictError("the checkout is being refreshed — retry in a moment")
        try:
            yield
        finally:
            merge.release()

    def _raise(
        self,
        handle: ProjectHandle,
        exc: GitError,
        *,
        tail: str = "the previous config stays served",
    ) -> NoReturn:
        """A git failure as the door may show it; git's own text goes to the log."""
        if exc.public or handle.errors_exposed:
            detail = str(exc)
        elif exc.transient:
            detail = "git could not reach the upstream or did not finish (the server log has why)"
        else:
            detail = (
                "git refused the fast-forward — the checkout has diverged from its upstream, "
                "or a local change collides with an incoming one (the server log has why)"
            )
        self.log(f"  [serve] checkout refresh of {handle.name} failed: {exc}")
        error = UnavailableError if exc.transient else ConflictError
        raise error(f"refresh failed, {tail}: {detail}") from exc

    def refresh(
        self,
        handle: ProjectHandle,
        *,
        actor: Actor | None = None,
        reload_always: bool = True,
    ) -> dict[str, Any]:
        """Fast-forward *handle*'s repository and reload every project in it.

        Raises :class:`NotReadyError` (not a checkout), :class:`ConflictError`
        (busy, or git refused) or :class:`UnavailableError` (git failed: the
        network, a timeout).
        """
        try:
            repository = self.repository_of(handle)
        except GitError as exc:
            self._raise(handle, exc)
        if repository is None:
            raise NotReadyError(
                f"project {handle.name!r} is not in a git checkout — there is nothing to "
                "refresh from"
            )
        refresh_lock, merge_lock = self._locks(repository)
        if not refresh_lock.acquire(blocking=False):
            raise ConflictError("a refresh of this checkout is already running — retry in a moment")
        try:
            try:
                upstream = fetch_upstream(repository, timeout=self.git_timeout)
            except GitError as exc:
                self._raise(handle, exc)
            with merge_lock:
                return self._merge_and_reload(
                    handle, repository, upstream, actor, reload_always=reload_always
                )
        finally:
            refresh_lock.release()

    def _merge_and_reload(
        self,
        handle: ProjectHandle,
        repository: Path,
        upstream: str,
        actor: Actor | None,
        *,
        reload_always: bool,
    ) -> dict[str, Any]:
        siblings = self._siblings(repository)
        busy = [f"{h.name}: {job}" for h in siblings for job in _running_jobs(h)]
        if busy:
            raise ConflictError(
                "the checkout is not refreshed while a job reads it ("
                + "; ".join(busy)
                + ") — retry when it finishes"
            )
        held: list[threading.Lock] = []
        failure: GitError | None = None
        warnings: dict[str, list[str]] = {}
        stuck: dict[str, list[str]] = {}
        try:
            for sibling in siblings:  # sorted by name: one lock order everywhere
                if not sibling.editor_lock.acquire(timeout=self.git_timeout):
                    raise ConflictError(
                        f"a config change to {sibling.name} is still being validated — "
                        "retry in a moment"
                    )
                held.append(sibling.editor_lock)
            # HEAD right before the merge: "moved" means THIS merge moved it
            before: str | None = None
            with contextlib.suppress(GitError):
                before = head_of(repository, timeout=self.git_timeout)
            try:
                merge_fast_forward(repository, timeout=self.git_timeout)
            except GitError as exc:
                failure = exc
            try:
                after: str | None = head_of(repository, timeout=self.git_timeout)
            except GitError:
                after = None  # unknown: assume it moved, and reload
            moved = after is None or before is None or after != before
            # owed also covers a HEAD moved OUTSIDE a refresh (a commit or pull
            # made in the checkout): the served config must follow the disk
            served_before = self._served_head.get(repository)
            owed = after is None or after != served_before
            # HEAD had moved since the selection was loaded, before this merge
            outside = served_before is not None and before is not None and before != served_before
            reloaded = owed or (reload_always and failure is None)
            if reloaded:
                for sibling in siblings:
                    warnings[sibling.name] = sibling.reload()
                    kept = [
                        w for w in warnings[sibling.name] if sibling.wording.kept_selection in w
                    ]
                    if kept:
                        stuck[sibling.name] = kept
                if after is not None and not stuck:
                    self._served_head[repository] = after
        finally:
            for lock in reversed(held):
                lock.release()
        for name, kept in stuck.items():
            # loud, and on every pass until fixed: the disk moved, the served
            # config did not, and jobs read the disk
            self.log(
                f"  [serve] RELOAD FAILED for {name} after the checkout moved — the previous "
                f"config is still served, and retried on the next refresh: {'; '.join(kept)}"
            )
        if outside and reloaded:
            self._record_move(
                repository,
                siblings,
                served_before,
                before,
                "a commit or pull made in the checkout",
                None,
                handle,
                include_requester=True,
            )
        if moved:
            self._record_move(
                repository,
                siblings,
                before,
                after,
                upstream,
                actor,
                handle,
                include_requester=actor is None or failure is not None,
            )
        if failure is not None:
            if reloaded and not stuck and moved:
                tail = "the checkout moved anyway and the config was re-read from it"
            elif reloaded and not stuck and outside:
                tail = (
                    "nothing was merged, but the checkout's HEAD had moved outside a refresh "
                    "(a commit or pull made in it), so the config was re-read from it"
                )
            else:
                tail = "the previous config stays served"
            self._raise(handle, failure, tail=tail)
        return {
            "upstream": upstream,
            "before": before,
            "after": after,
            "moved": moved,
            "projects": [h.name for h in siblings],
            "warnings": {name: w for name, w in warnings.items() if w},
            "reload_failed": sorted(stuck),
        }

    def _record_move(
        self,
        repository: Path,
        siblings: Sequence[ProjectHandle],
        before: str | None,
        after: str | None,
        upstream: str,
        actor: Actor | None,
        requester: ProjectHandle,
        *,
        include_requester: bool,
    ) -> None:
        """A log line, and an audit row in every project whose checkout moved.

        A successful ``refresh_project`` row records the move for the requester
        (with before/after), so the requester is skipped then; every OTHER
        project of the repository — and every project, for the loop or after a
        failure whose row carries no before/after — gets ``checkout_moved``.
        """
        from abkit.control import actions
        from abkit.control.actor import Actor as ActorType

        self.log(
            f"  [serve] refreshed {repository.name}: {(before or '?')[:12]} → "
            f"{(after or '?')[:12]} ({upstream}); reloaded " + ", ".join(h.name for h in siblings)
        )
        who = actor if actor is not None else ActorType(identity=None, via="system")
        for sibling in siblings:
            if sibling is requester and not include_requester:
                continue
            actions._emit(  # noqa: SLF001 — the one audit path
                sibling,
                actions.ActionEvent(
                    actor=who,
                    action="checkout_moved",
                    project=sibling.name,
                    target=None,
                    outcome="ok",
                    detail={"before": before, "after": after, "upstream": upstream},
                ),
            )

    # ── the --checkout-refresh loop ─────────────────────────────────────────

    def refresh_all(self) -> None:
        """One pass over every repository; failures are logged, never raised."""
        seen: set[Path] = set()
        for handle in sorted(self.registry.handles, key=lambda h: h.name):
            try:
                repository = self.repository_of(handle)
            except GitError as exc:
                self.log(f"  [serve] checkout refresh of {handle.name} failed: {exc}")
                continue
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
            try:
                outside = self.repository_of(handle) is None
            except GitError as exc:
                self.log(
                    f"  [serve] --checkout-refresh: project {handle.name!r}: git cannot read "
                    f"its checkout: {exc}"
                )
                continue
            if outside:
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
    "MERGE_TIMEOUT_FLOOR",
    "MIN_INTERVAL_SECONDS",
    "CheckoutRefresher",
    "GitError",
    "fetch_upstream",
    "git_env",
    "head_of",
    "merge_fast_forward",
    "parse_interval_seconds",
    "repository_root",
]

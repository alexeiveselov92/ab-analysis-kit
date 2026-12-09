"""Per-identity budget for warehouse-cost calls (m17 D4).

The ``plan_*`` tools render metric SQL over a history window. Reading persisted
rows is cheap; these are not. So each identity may make at most N of them per
rolling minute, and every anonymous caller shares a smaller budget. It is held
in memory, PER REPLICA: behind a load balancer with R replicas the effective
ceiling is R×N. That is stated, not hidden (the deployment guide says so).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable

from abkit.control.errors import RateLimitedError

WINDOW_SECONDS = 60.0


class PlanBudget:
    """A rolling-window counter per identity; ``admit`` raises when spent."""

    def __init__(
        self,
        per_identity: int,
        anonymous: int,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limits = (per_identity, anonymous)
        self._clock = clock
        self._calls: dict[str | None, deque[float]] = {}
        self._lock = threading.Lock()

    def admit(self, tool: str, identity: str | None) -> None:
        # case-folded like the roles and the audit: `Ana@x` is `ana@x`'s budget
        if identity is not None:
            identity = identity.strip().lower() or None
        limit = self._limits[1] if identity is None else self._limits[0]
        now = self._clock()
        with self._lock:
            self._prune(now)
            calls = self._calls.setdefault(identity, deque())
            if len(calls) >= limit:
                who = "anonymous callers" if identity is None else identity
                raise RateLimitedError(
                    f"{tool}: the warehouse budget for {who} is spent ({limit} calls per minute "
                    "on this server, shared by planning and report builds) — retry in a minute"
                )
            calls.append(now)

    def _prune(self, now: float) -> None:
        """Drop expired calls, and identities with none left — the map grows
        with the identities seen in the last minute, not with every identity
        ever seen."""
        for key in list(self._calls):
            calls = self._calls[key]
            while calls and now - calls[0] >= WINDOW_SECONDS:
                calls.popleft()
            if not calls:
                del self._calls[key]


class InflightLimit:
    """A cap on worker threads still running, abandoned ones included (D12).

    A timed-out call returns to its client at once, but its thread keeps
    running until the database (or the CPU-bound planning work) finishes. The
    permit is taken BEFORE the thread starts and released by the thread
    itself when it ends. So abandoned threads keep counting, and a slow
    warehouse cannot turn ordinary traffic into an unbounded pile of threads;
    over the cap a call answers "busy" at once.
    """

    def __init__(self, limit: int) -> None:
        self._semaphore = threading.BoundedSemaphore(limit)
        self.limit = limit

    def try_enter(self) -> bool:
        return self._semaphore.acquire(blocking=False)

    def leave(self) -> None:
        self._semaphore.release()

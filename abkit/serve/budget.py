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

from abkit.control.errors import ConflictError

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
        limit = self._limits[1] if identity is None else self._limits[0]
        now = self._clock()
        with self._lock:
            calls = self._calls.setdefault(identity, deque())
            while calls and now - calls[0] >= WINDOW_SECONDS:
                calls.popleft()
            if len(calls) >= limit:
                who = "anonymous callers" if identity is None else identity
                raise ConflictError(
                    f"{tool}: the planning budget for {who} is spent ({limit} per minute on "
                    "this server) — retry in a minute"
                )
            calls.append(now)

"""A job read never shows a terminal status without the terminal record.

The pump thread sets the live job's status ("done") and only THEN runs
``JobRecorder.on_finish``, whose store write carries the outcome, results and
return code. ``writes.get_job`` used to overlay the live status on a record
that still said "running", so a read in between answered "done" with a null
outcome — and the M17 exit gate's poller, which stops at the first non-running
status, failed on it in CI (PR #138, the E2E ClickHouse job).

Here the window is held open on purpose: the store's terminal write blocks
until the test releases it. No Docker, no sleep-and-hope.
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from abkit.control import writes
from abkit.control.confirm import Confirmer
from abkit.control.platform import JobRecorder, PlatformStore
from abkit.control.roles import RoleBook
from abkit.tuning.jobs import JobManager

ANALYST = "ana@x.io"
EXPERIMENT = "exp"
RESULT = {"command": "run", "experiment": EXPERIMENT, "status": "completed"}
CHILD = f"print('computing'); print('::abk-result::' + {json.dumps(json.dumps(RESULT))})"


class HeldStore:
    """An in-memory job store whose TERMINAL write waits for ``release``."""

    replica = "here"

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.held = threading.Event()
        self.release = threading.Event()

    def write_job(self, record: dict[str, Any]) -> None:
        if record["status"] != "running":
            self.held.set()
            assert self.release.wait(10), "the test never released the terminal write"
        self.rows[record["job_id"]] = dict(record)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self.rows.get(job_id)
        # the real store's read shaping: JSON columns decoded
        return None if row is None else PlatformStore._shape(row)  # noqa: SLF001


def test_a_read_between_the_child_exit_and_the_terminal_write_says_running(tmp_path: Path):
    store = HeldStore()
    jobs = JobManager(id_bytes=16, env_extra={"ABK_RESULT_LINE": "1"}, **JobRecorder(store).hooks())
    handle = SimpleNamespace(name="demo", jobs=jobs, errors_exposed=False)
    ctx = writes.WriteContext(
        roles=RoleBook(analysts=frozenset({ANALYST})),
        confirmer=Confirmer(b"c" * 40),
        prefix=(),
        stores={"demo": store},  # type: ignore[dict-item]
    )
    job = jobs.spawn(
        "run",
        "run exp",
        [sys.executable, "-c", CHILD],
        cwd=tmp_path,
        env={},
        experiment=EXPERIMENT,
        meta={"actor": ANALYST, "via": "mcp"},
    )
    try:
        assert store.held.wait(10), "the job never reached its terminal write"
        # the window: the child has exited and the live job is terminal, but
        # the record with the outcome has not landed
        with job.lock:
            assert job.status == "done"
        assert store.rows[job.id]["status"] == "running"

        mid = writes.get_job(handle, ctx, ANALYST, job.id)  # type: ignore[arg-type]
        assert mid["status"] == "running", mid
        assert mid["outcome"] is None
        assert mid["log_tail"] == ["computing"]  # the live log still shows
        log = writes.get_job_log(handle, ctx, ANALYST, job.id)  # type: ignore[arg-type]
        assert (log["status"], log["returncode"]) == ("running", None), log
        assert log["lines"] == ["computing"]
    finally:
        store.release.set()
        assert job.pump is not None
        job.pump.join(10)
        jobs.shutdown()

    done = writes.get_job(handle, ctx, ANALYST, job.id)  # type: ignore[arg-type]
    assert (done["status"], done["outcome"], done["returncode"]) == ("done", "completed", 0), done
    assert [r["experiment"] for r in done["results"]] == [EXPERIMENT]
    log = writes.get_job_log(handle, ctx, ANALYST, job.id)  # type: ignore[arg-type]
    assert (log["status"], log["returncode"]) == ("done", 0), log

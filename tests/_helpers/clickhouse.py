"""Docker gating and the seed loader for the real-ClickHouse e2e modules.

Shared by ``tests/e2e/test_first_run_clickhouse.py`` (the M2/M9/M10 legs) and
``tests/e2e/test_m17_exit_gate.py`` (the M17 exit gate), so both skip — or,
under ``ABK_REQUIRE_DOCKER=1`` (CI's ClickHouse job), fail — for one reason.
"""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

#: How long `docker info` may take. Docker Desktop pauses its VM when idle
#: (Resource Saver), and the first call after that took 11 s on a dev machine —
#: past the old 10 s limit, so this whole module skipped on the first run after
#: a break and ran on the next. Every xdist worker also asks at collection, all
#: at once.
DOCKER_PROBE_TIMEOUT = 60


def _docker_unavailable_reason() -> str | None:
    """Why this module cannot reach Docker, or ``None`` when it can."""
    if shutil.which("docker") is None:
        return "Docker not available: no `docker` on PATH"
    try:
        probe = subprocess.run(
            ["docker", "info"], capture_output=True, text=True, timeout=DOCKER_PROBE_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return f"Docker not available: `docker info` did not answer in {DOCKER_PROBE_TIMEOUT} s"
    except OSError as exc:
        return f"Docker not available: `docker info` could not start ({exc})"
    if probe.returncode != 0:
        lines = probe.stderr.strip().splitlines()
        detail = lines[-1] if lines else ""
        return f"Docker not available: `docker info` exited {probe.returncode} {detail}".rstrip()
    return None


UNAVAILABLE = _docker_unavailable_reason()
if UNAVAILABLE is not None and os.environ.get("ABK_REQUIRE_DOCKER") == "1":
    # CI's ClickHouse job sets this: there a skip would turn the job green with
    # nothing run, so a missing Docker is an error.
    pytest.fail(f"ABK_REQUIRE_DOCKER=1 but {UNAVAILABLE}", pytrace=False)

#: A module using the container applies this itself (a helper's own
#: ``pytestmark`` does not reach the module that imports it).
SKIP_WITHOUT_DOCKER = pytest.mark.skipif(UNAVAILABLE is not None, reason=UNAVAILABLE or "")


def iter_seed_statements(seed: str):
    """Yield each executable statement from the seed SQL.

    Strips full-line ``--`` comments FIRST, then splits on ``;``. Order matters:
    the previous naive ``split(';')``-then-``startswith('--')`` skip was doubly
    broken — (a) the file-header comment shares a chunk with ``CREATE DATABASE
    IF NOT EXISTS analytics``, so that whole chunk (and the DB creation) was
    discarded, and (b) a comment line itself contains a ``;`` ("…their k % 14-th
    day); treatment also spends ~15% more."), so splitting first tore the
    comment across two chunks and leaked prose into the next statement. Removing
    comment lines before the split fixes both. Real users load the file via
    ``clickhouse-client --multiquery`` (comment-aware); only this Python loader
    needed the fix.
    """
    no_comments = "\n".join(line for line in seed.splitlines() if not line.strip().startswith("--"))
    for chunk in no_comments.split(";"):
        body = chunk.strip()
        if body:
            yield body


CLICKHOUSE_IMAGE = "clickhouse/clickhouse-server:24.3"

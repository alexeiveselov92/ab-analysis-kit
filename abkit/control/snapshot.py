"""A saved report: one experiment's page, with every reply it reads baked in.

The report a person downloads is the web's own experiment page — the same
renderer (``abkit/serve/assets/platform.js``), opened from a file. Instead of
asking ``/api/v1``, the page reads the replies collected here, keyed exactly as
it would have asked for them (:func:`snapshot_key`, mirrored by the client's
``snapshotClient``). A second renderer for the same experiment drifted from the
web the moment the web was redesigned, and the old one carried details the web
lacked; one renderer cannot.

Only this experiment is in it: the board carries its entry alone, and nothing
here reads another experiment, the project's jobs or its audit. Every read goes
through ``reads``/``queries``, the functions the API routes call, so the file
holds the same redactions the door applies (row errors, metric SQL).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlencode

from abkit import __version__
from abkit.control import queries, reads
from abkit.control.errors import ControlError, NotFoundError
from abkit.control.project import ProjectHandle

#: The series length the page asks for (``fetchSeries`` in the web).
SERIES_LIMIT = 500
#: The reply that stands for a read that failed when the report was built.
ERROR_KEY = "__abk_error__"

_SAFE = "-_.!~*'()"  # what encodeURIComponent leaves alone
#: A busy pool, a spent budget, a timeout: retry the whole report, never bake them in.
_TRANSIENT = frozenset({429, 503, 504})


def _enc(part: str) -> str:
    return quote(part, safe=_SAFE)


def snapshot_key(path: str, query: dict[str, str] | None = None) -> str:
    """The key a reply is stored under: the API path plus its query, sorted.

    The client builds the same string (``URLSearchParams`` over the sorted
    entries), so a reply is found by the request the page would have sent.
    """
    if not query:
        return path
    return f"{path}?{urlencode(sorted(query.items()))}"


def _failed(exc: BaseException, handle: ProjectHandle) -> dict[str, Any]:
    if isinstance(exc, ControlError):
        return {ERROR_KEY: str(exc), "status": exc.http_status}
    detail = str(exc) if handle.errors_exposed else type(exc).__name__
    return {ERROR_KEY: f"could not be read when this report was saved ({detail})", "status": 500}


def build_snapshot(
    handle: ProjectHandle, name: str, *, generated_at: datetime | None = None
) -> dict[str, Any]:
    """Every reply the experiment page reads, for one experiment.

    Raises :class:`~abkit.control.errors.NotFoundError` for an unknown name;
    a read that fails for any other reason is stored as a failed reply, so the
    page shows that section's own error and the rest of the report.
    """
    from abkit.tuning.dashboard_server import DEFAULT_WINDOW_PRESET  # noqa: PLC0415

    if handle.experiment_entry(name) is None:  # a name in a PATH: 404, not a body's 400
        raise NotFoundError(f"unknown experiment: {name}")
    when = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    project = handle.name
    base = f"/projects/{_enc(project)}"
    exp = f"{base}/experiments/{_enc(name)}"
    replies: dict[str, Any] = {}

    def put(path: str, read: Any, query: dict[str, str] | None = None) -> Any:
        try:
            reply = read()
        except ControlError as exc:
            if exc.http_status in _TRANSIENT:
                raise  # a busy pool is not a fact about the experiment: the caller retries
            replies[snapshot_key(path, query)] = _failed(exc, handle)
            return None
        except Exception as exc:  # noqa: BLE001 — one failed section, not a failed report
            replies[snapshot_key(path, query)] = _failed(exc, handle)
            return None
        replies[snapshot_key(path, query)] = reply
        return reply

    replies["/me"] = {
        "identity": None,
        "roles": [],
        "writes": False,
        "config_writes": None,
        "checkout_refresh": False,
    }
    replies["/projects"] = {
        "abkit_version": __version__,
        "count": 1,
        "default_project": project,
        "projects": [{"name": project, "experiments": 1, "metrics": len(handle.metrics)}],
    }
    board = queries.board(handle)
    board = {**board, "experiments": [e for e in board["experiments"] if e.get("name") == name]}
    replies[f"{base}/board"] = board
    window = str(board.get("initial_window") or DEFAULT_WINDOW_PRESET)
    put(
        f"{exp}/row",
        lambda: reads.redact_row_error(handle, queries.experiment_row(handle, name, window)),
        {"window": window},
    )
    put(exp, lambda: reads.get_experiment(handle, name))
    results = put(f"{exp}/results", lambda: reads.get_results_overview(handle, name))
    put(f"{exp}/calibration", lambda: reads.get_calibration(handle, name))
    put(f"{exp}/traffic", lambda: reads.get_traffic_check(handle, name))
    if results:
        control = results.get("control")
        for comparison in results.get("comparisons", []):
            metric = comparison["metric"]
            for pair in comparison.get("pairs", []):
                if not pair.get("looks"):
                    continue
                treatment = pair["treatment"]
                put(
                    f"{exp}/series",
                    lambda m=metric, t=treatment: reads.query_series(
                        handle, name, m, pair=(control, t), limit=SERIES_LIMIT
                    ),
                    {
                        "limit": str(SERIES_LIMIT),
                        "metric": metric,
                        "pair": f"{control},{treatment}",
                    },
                )
    return {
        "version": __version__,
        "project": project,
        "experiment": name,
        "generated_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "replies": replies,
    }

"""Typed errors for the control layer (m17 APP-1).

Every query and action raises a :class:`ControlError` subclass for an EXPECTED
failure — an unknown experiment, a malformed argument, an invalid or stale
config, a busy pipeline, no database yet, a server going away — so each door
maps it to its own surface without parsing messages: ``abk dashboard`` to an
HTTP status (:attr:`ControlError.http_status`), ``abk mcp`` to a tool-call
error. That includes failures raised by the seams underneath: a config the
editor seam refuses (a ``ValueError`` in ``tuning/config_files.py``), an
unknown window preset, a job registry shutting down — each is re-raised as a
``ControlError`` with its message unchanged. Unexpected failures stay ordinary
exceptions: a server-side ``OSError`` during a write is one, and its door
answers it as an internal error.

Two departures from the detectkit donor, both for the dashboard's sake:

* The 400-class errors ALSO subclass :class:`ValueError`. The dashboard's POST
  handler has always answered ``ValueError`` with a 400 carrying
  ``str(exc)``, and its tests pin the bytes of those replies. Inheriting keeps
  every one of them identical without a second mapping beside the first.
* :class:`NotFoundError` is a 404 and deliberately NOT a ``ValueError``. An
  unknown name in a request BODY is a malformed request (400, the dashboard's
  rule since DASH-4), so the layer raises :class:`InvalidRequestError` there.
  It raises :class:`NotFoundError` only for a name in the PATH.
"""

from __future__ import annotations


class ControlError(Exception):
    """Base class for every expected control-layer failure."""

    http_status = 400


class InvalidRequestError(ControlError, ValueError):
    """An argument is malformed, out of range, or names nothing served."""


class NotFoundError(ControlError):
    """The experiment, job or project a request's PATH names does not exist."""

    http_status = 404


class ConflictError(ControlError, ValueError):
    """Valid, but not now: a pipeline job is running, a digest is stale, the
    experiment has a live job, or every pooled connection is in use.

    Kept at 400, not 409, so the dashboard's replies stay byte-identical.
    """


class BusyError(ConflictError):
    """Every pooled connection is in use, or the door's in-flight cap is reached.

    503, not the 400 of an ordinary conflict: it is a "retry shortly", and a
    gateway or client that retries on 503 should.
    """

    http_status = 503


class RateLimitedError(ConflictError):
    """The caller's budget for warehouse-cost calls is spent. 429 (retry later)."""

    http_status = 429


class ForbiddenError(ControlError):
    """The actor may not do this: no identity, or a role too low (APP-5)."""

    http_status = 403


class NotReadyError(ControlError, ValueError):
    """The project cannot answer a database question: it was opened without a
    profile, or the profile's database is unreachable."""


class UnavailableError(ControlError):
    """The door is shutting down: the job registry refused a spawn and killed
    the child it had just created. 503, not the busy 400 — "try later" would
    be a lie about a server that is going away."""

    http_status = 503

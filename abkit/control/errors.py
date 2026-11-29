"""Typed errors for the control layer (m17 APP-1).

Every query and action raises a :class:`ControlError` subclass for an EXPECTED
failure — an unknown experiment, a malformed argument, a busy pipeline, no
database yet — so each door maps it to its own surface without parsing
messages: ``abk dashboard`` to an HTTP status (:attr:`ControlError.http_status`),
``abk mcp`` to a tool-call error. Unexpected failures stay ordinary exceptions.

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


class ForbiddenError(ControlError):
    """The actor may not do this: no identity, or a role too low (APP-5)."""

    http_status = 403


class NotReadyError(ControlError, ValueError):
    """The project cannot answer a database question: it was opened without a
    profile, or the profile's database is unreachable."""

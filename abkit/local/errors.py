"""The local path's one expected-failure type."""

from __future__ import annotations


class LocalError(ValueError):
    """A refusal the caller can act on: a bad file, missing settings, a skew.

    A ``ValueError`` so a door maps it to "the caller's request" (400 / a tool
    error carrying the message), never to a server bug.
    """


__all__ = ["LocalError"]

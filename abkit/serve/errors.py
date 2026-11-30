"""Errors of ``abk serve`` (m17 APP-4)."""

from __future__ import annotations


class ServeError(Exception):
    """The server cannot start: a bad setting, a project that will not open."""


class ServeDependencyMissing(ServeError):
    """The optional ``[serve]`` extra (the MCP SDK and uvicorn) is not installed."""

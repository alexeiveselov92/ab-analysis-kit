"""Errors of the MCP doors (m17 APP-3)."""

from __future__ import annotations


class McpError(Exception):
    """A door could not start: a project that will not open, a bad argument."""


class McpDependencyMissing(McpError):
    """The optional ``[serve]`` extra (the MCP SDK) is not installed."""

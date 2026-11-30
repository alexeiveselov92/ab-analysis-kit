"""abkit's MCP doors (m17 APP-3): the declaration table and the stdio server.

Nothing outside the doors imports this package, and it imports the ``mcp`` SDK
only when a server is built (the optional ``[serve]`` extra). See
:mod:`abkit.mcp.server`.
"""

from abkit.mcp.declarations import TOOLS, ToolDecl, for_door, naming_violations
from abkit.mcp.errors import McpDependencyMissing, McpError

__all__ = [
    "TOOLS",
    "McpDependencyMissing",
    "McpError",
    "ToolDecl",
    "for_door",
    "naming_violations",
]

"""MCP server 1 of 2: read-only knowledge tools (control catalog and reference clauses).

Run standalone to inspect it:  python -m ai_compliance_agent.mcp_servers.knowledge_server
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from ai_compliance_agent.tools import registry

server = MCPServer(
    registry.KNOWLEDGE_SERVER,
    instructions="Read-only access to the SOC 2 control catalog and reference policy clauses.",
)
_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


@server.tool(annotations=_READ_ONLY)
def search_controls(query: str, top_k: int = 8) -> dict[str, Any]:
    """Hybrid search (BM25 plus vectors, fused with RRF) over the SOC 2 control catalog."""

    return registry.search_controls(query, top_k)


@server.tool(annotations=_READ_ONLY)
def get_control(control_id: str) -> dict[str, Any]:
    """Return the authoritative catalog record for one control ID, e.g. CC8.1."""

    return registry.get_control(control_id)


@server.tool(annotations=_READ_ONLY)
def search_references(query: str, control_id: str = "", top_k: int = 2) -> dict[str, Any]:
    """Reference policy clauses for drafting remediation text, optionally for one control."""

    return registry.search_references(query, control_id, top_k)


if __name__ == "__main__":
    server.run()

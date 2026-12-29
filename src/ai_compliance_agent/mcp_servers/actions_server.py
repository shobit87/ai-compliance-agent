"""MCP server 2 of 2: actions. The only server that can change anything.

Kept separate from the knowledge server on purpose. Read tools and write tools live in
different processes, so the write surface is small, easy to audit and easy to switch off.

Run standalone:  python -m ai_compliance_agent.mcp_servers.actions_server
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from ai_compliance_agent.tools import registry

server = MCPServer(
    registry.ACTIONS_SERVER,
    instructions="Creates and lists remediation tickets. Writes require a named approver.",
)


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
def create_remediation_ticket(
    run_id: str,
    control_id: str,
    title: str,
    severity: str,
    owner_role: str,
    due_days: int,
    description: str,
    approved_by: str,
) -> dict[str, Any]:
    """Create a remediation ticket. Idempotent per run and control. Needs approved_by."""

    return registry.create_remediation_ticket(
        run_id, control_id, title, severity, owner_role, due_days, description, approved_by
    )


@server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
def list_tickets(run_id: str = "") -> dict[str, Any]:
    """List remediation tickets, optionally for one run."""

    return registry.list_tickets(run_id)


if __name__ == "__main__":
    server.run()

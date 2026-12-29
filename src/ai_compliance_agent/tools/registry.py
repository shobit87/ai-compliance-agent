"""The tools, defined once.

The same functions are exposed by the MCP servers and called directly by the in-process
transport, so both paths run identical code. Access class (read or write) is declared
here, on the client side. The gateway enforces it and does not rely on what a server
claims about its own tools.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from ai_compliance_agent.controls import CONTROL_INDEX, control_to_dict
from ai_compliance_agent.rag.corpus import get_knowledge_retriever, reference_index
from ai_compliance_agent.tools import ticket_store

Access = Literal["read", "write"]
_SEVERITIES = {"low", "medium", "high", "critical"}


def search_controls(query: str, top_k: int = 8) -> dict[str, Any]:
    """Hybrid search (BM25 plus vectors, fused with RRF) over the SOC 2 control catalog."""

    retriever = get_knowledge_retriever()
    hits = retriever.search(query, max(1, min(top_k, 20)), kind="control")
    return {
        "embedder": retriever.embedder_name,
        "hits": [
            {
                "control_id": hit.id,
                "name": hit.metadata.get("name", ""),
                "category": hit.metadata.get("category", ""),
                "score": round(hit.score, 5),
                "bm25_rank": hit.bm25_rank,
                "vector_rank": hit.vector_rank,
            }
            for hit in hits
        ],
    }


def get_control(control_id: str) -> dict[str, Any]:
    """Return the authoritative catalog record for one control ID."""

    control = CONTROL_INDEX.get(control_id.strip().upper())
    if control is None:
        return {"found": False, "control_id": control_id}
    return {"found": True, **control_to_dict(control)}


def search_references(query: str, control_id: str = "", top_k: int = 2) -> dict[str, Any]:
    """Reference policy clauses for drafting. With a control_id, only clauses mapped to it."""

    retriever = get_knowledge_retriever()
    clauses = reference_index()
    hits = retriever.search(query, 16, kind="reference")
    wanted = control_id.strip().upper()
    results = []
    for hit in hits:
        clause = clauses[hit.id]
        if wanted and wanted not in clause.control_ids:
            continue
        results.append(
            {
                "id": clause.id,
                "title": clause.title,
                "control_ids": list(clause.control_ids),
                "text": clause.text,
                "score": round(hit.score, 5),
            }
        )
    if wanted and not results:
        # Retrieval missed, but the mapping is known: return mapped clauses in file order.
        results = [
            {"id": c.id, "title": c.title, "control_ids": list(c.control_ids), "text": c.text, "score": 0.0}
            for c in clauses.values()
            if wanted in c.control_ids
        ]
    return {"hits": results[: max(1, min(top_k, 5))]}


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
    """Create a remediation ticket. Refuses to run without a named approver."""

    if not approved_by.strip():
        raise ValueError("create_remediation_ticket requires approved_by.")
    if control_id.strip().upper() not in CONTROL_INDEX:
        raise ValueError(f"Unknown control_id: {control_id}")
    if severity not in _SEVERITIES:
        raise ValueError(f"Unknown severity: {severity}")
    if not 1 <= int(due_days) <= 365:
        raise ValueError("due_days must be between 1 and 365.")
    return ticket_store.create_ticket(
        run_id=run_id,
        control_id=control_id.strip().upper(),
        title=title.strip()[:200],
        severity=severity,
        owner_role=owner_role.strip()[:120],
        due_days=int(due_days),
        description=description.strip()[:2000],
        approved_by=approved_by.strip()[:120],
    )


def list_tickets(run_id: str = "") -> dict[str, Any]:
    """List remediation tickets, optionally for one run."""

    return {"tickets": ticket_store.list_tickets(run_id)}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    server: str
    access: Access
    fn: Callable[..., dict[str, Any]]


KNOWLEDGE_SERVER = "compliance-knowledge"
ACTIONS_SERVER = "compliance-actions"

TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec("search_controls", KNOWLEDGE_SERVER, "read", search_controls),
        ToolSpec("get_control", KNOWLEDGE_SERVER, "read", get_control),
        ToolSpec("search_references", KNOWLEDGE_SERVER, "read", search_references),
        ToolSpec("create_remediation_ticket", ACTIONS_SERVER, "write", create_remediation_ticket),
        ToolSpec("list_tickets", ACTIONS_SERVER, "read", list_tickets),
    )
}

SERVER_MODULES: dict[str, str] = {
    KNOWLEDGE_SERVER: "ai_compliance_agent.mcp_servers.knowledge_server",
    ACTIONS_SERVER: "ai_compliance_agent.mcp_servers.actions_server",
}

"""Human approval gate and the remediation executor.

These two nodes are not agents. They are the control point between analysis (read-only)
and action (write). The graph pauses here with a LangGraph interrupt and resumes only when
a person approves or rejects. Write tools cannot run any other way: the tool gateway
refuses them without the approval record created here.
"""

from __future__ import annotations

from langgraph.types import interrupt

from ai_compliance_agent.models import ApprovalDecision
from ai_compliance_agent.state import (
    WorkflowState,
    append_history,
    begin,
    flag_human_review,
    now_iso,
)
from ai_compliance_agent.tools.gateway import ToolError, get_gateway

GATE = "ApprovalGate"
EXECUTOR = "RemediationExecutor"
TICKET_SEVERITIES = ("critical", "high")


def propose_actions(state: WorkflowState) -> list[dict]:
    """One ticket per open finding of high or critical severity that has a plan item."""

    items = {
        item["control_id"]: item
        for item in state["implementation_plan"].get("items", [])
        if item["control_id"]
    }
    proposals = []
    for finding in state["compliance_findings"]:
        if finding["status"] == "met" or finding["severity"] not in TICKET_SEVERITIES:
            continue
        item = items.get(finding["control_id"])
        if item is None:
            continue
        proposals.append(
            {
                "tool": "create_remediation_ticket",
                "control_id": finding["control_id"],
                "title": f"{finding['control_id']} {finding['control_name']}: remediate {finding['status']}",
                "severity": finding["severity"],
                "owner_role": item["owner_role"] or "Control Owner",
                "due_days": item["due_days"],
                "description": f"{item['action']} Acceptance: {item['acceptance_criteria']}",
            }
        )
    return proposals


def approval_gate(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    proposals = propose_actions(updated)
    updated["pending_actions"] = proposals

    if not proposals:
        updated["approval"] = {"decision": "not_required", "ts": now_iso()}
        append_history(
            updated, "ApprovalGate: no write actions proposed.", agent=GATE, action="approval"
        )
        return updated
    if updated["approval_policy"] == "skip":
        updated["approval"] = {"decision": "skipped", "ts": now_iso()}
        append_history(
            updated,
            f"ApprovalGate: {len(proposals)} ticket(s) proposed but not created "
            "(approval_policy=skip, write tools never run unattended).",
            agent=GATE,
            action="approval",
        )
        return updated

    # Execution stops here until a human answers. On resume the node runs again from the
    # top, so everything above this line must be free of side effects.
    answer = interrupt(
        {
            "type": "approval_request",
            "run_id": updated["run_id"],
            "message": f"Create {len(proposals)} remediation ticket(s)?",
            "actions": proposals,
        }
    )
    decision = ApprovalDecision.model_validate(answer)
    updated["approval"] = {
        "decision": decision.decision,
        "approver": decision.approver,
        "note": decision.note,
        "run_id": updated["run_id"],
        "ts": now_iso(),
    }
    append_history(
        updated,
        f"ApprovalGate: {decision.approver} chose to {decision.decision} "
        f"{len(proposals)} proposed ticket(s)."
        + (f" Note: {decision.note}" if decision.note else ""),
        agent=GATE,
        action="approval",
        decision=decision.decision,
        approver=decision.approver,
    )
    return updated


def remediation_executor(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    approval = updated["approval"]
    if approval.get("decision") != "approve":
        append_history(
            updated,
            f"RemediationExecutor created no tickets (decision: {approval.get('decision', 'none')}).",
            agent=EXECUTOR,
            action="skip",
        )
        return updated

    calls = [
        (action["tool"], {k: v for k, v in action.items() if k != "tool"})
        for action in updated["pending_actions"]
    ]
    try:
        batch = get_gateway().call_many(calls, run_id=updated["run_id"], approval=approval)
    except ToolError as exc:
        updated["tool_calls"].extend(getattr(exc, "records", []))
        flag_human_review(updated, f"Ticket creation failed: {exc}", agent=EXECUTOR)
        return updated

    updated["tool_calls"].extend(batch.records)
    updated["tickets"] = batch.results
    updated["pending_actions"] = []
    append_history(
        updated,
        f"RemediationExecutor created {len(batch.results)} ticket(s) through the "
        f"{batch.records[0]['transport']} tool transport, approved by {approval['approver']}: "
        + ", ".join(ticket.get("ticket_id", "?") for ticket in batch.results),
        agent=EXECUTOR,
        action="write",
    )
    return updated

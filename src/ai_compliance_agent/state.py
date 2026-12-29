"""Typed state shared across LangGraph nodes.

Agents never call each other. Each one reads this state, adds its part and returns it.
Everything in here is plain JSON-friendly data so it can be checkpointed, streamed to the
UI and written to the audit record without conversion.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, Literal, TypedDict

ArtifactStatus = Literal["draft", "needs_revision", "approved"]


class Artifact(TypedDict, total=False):
    owner: str
    content: str
    status: ArtifactStatus
    critic_notes: list[str]


class WorkflowState(TypedDict, total=False):
    # ---- input
    run_id: str
    request: str
    document_path: str | None
    original_document_name: str | None
    approval_policy: str  # "manual" waits for a human, "skip" never runs write tools
    inject_faults: list[str]  # explicit, labelled fault injection for demos and tests

    # ---- scope (Coordinator)
    framework: str
    topic: str | None
    topic_label: str | None
    scope_notes: list[str]
    analysis_mode: str | None

    # ---- document intelligence (Document Reviewer)
    document_text: str | None
    document_sha256: str | None
    document_stats: dict[str, Any]
    document_chunks: list[dict[str, Any]]
    extraction_method: str | None
    document_tone: str | None
    grammar_score: float | None
    pii_findings: list[dict[str, Any]]
    control_scope: list[dict[str, Any]]
    analysis_summary: str | None
    compliance_findings: list[dict[str, Any]]
    document_recommendations: list[str]

    # ---- planning and implementation
    tasks: list[str]
    task_plan: list[dict[str, Any]]
    implementation_plan: dict[str, Any]
    corrected_document: str | None
    artifacts: list[Artifact]

    # ---- critic loop bookkeeping
    plan_retries: int
    implementation_retries: int
    verification_retries: int
    critic_feedback: dict[str, list[str]]
    critic_verdicts: dict[str, str]

    # ---- verification, tools and approval
    verification_issues: list[dict[str, Any]]
    replan_count: int
    plan_retry_base: int  # retries already used before the last replan
    implementation_retry_base: int
    compliance_gaps: list[str]
    compliance_score: float | None
    coverage: dict[str, Any]
    needs_human_review: list[str]
    tool_calls: list[dict[str, Any]]
    pending_actions: list[dict[str, Any]]
    approval: dict[str, Any]
    tickets: list[dict[str, Any]]

    # ---- output and audit
    usage: list[dict[str, Any]]
    documentation: str | None
    history: list[str]
    audit_events: list[dict[str, Any]]


_LIST_KEYS = (
    "tasks", "artifacts", "compliance_gaps", "history", "document_recommendations",
    "compliance_findings", "scope_notes", "document_chunks", "pii_findings", "control_scope",
    "task_plan", "needs_human_review", "tool_calls", "pending_actions", "tickets", "usage",
    "audit_events", "inject_faults", "verification_issues",
)
_NONE_KEYS = (
    "documentation", "document_path", "document_text", "original_document_name",
    "document_tone", "grammar_score", "corrected_document", "analysis_summary",
    "analysis_mode", "document_sha256", "extraction_method", "topic", "topic_label",
    "compliance_score",
)
_DICT_KEYS = (
    "document_stats", "implementation_plan", "critic_feedback", "critic_verdicts",
    "coverage", "approval",
)
_INT_KEYS = (
    "plan_retries", "implementation_retries", "verification_retries", "replan_count",
    "plan_retry_base", "implementation_retry_base",
)


def ensure_defaults(state: WorkflowState) -> WorkflowState:
    """Guarantee every key exists so no agent has to guard against a missing field."""

    for key in _LIST_KEYS:
        state.setdefault(key, [])  # type: ignore[misc]
    for key in _NONE_KEYS:
        state.setdefault(key, None)  # type: ignore[misc]
    for key in _DICT_KEYS:
        state.setdefault(key, {})  # type: ignore[misc]
    for key in _INT_KEYS:
        state.setdefault(key, 0)  # type: ignore[misc]
    state.setdefault("request", "")
    state.setdefault("framework", "SOC 2")
    state.setdefault("approval_policy", "manual")
    state.setdefault("run_id", "local")
    return state


def begin(state: WorkflowState) -> WorkflowState:
    """Every agent starts here: private deep copy plus defaults.

    The deep copy matters. LangGraph hands a node the checkpointed state; mutating its
    lists in place would silently rewrite earlier checkpoints.
    """

    return ensure_defaults(copy.deepcopy(dict(state)))  # type: ignore[arg-type]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append_history(
    state: WorkflowState, entry: str, *, agent: str = "", action: str = "note", **detail: Any
) -> WorkflowState:
    """Audit trail: a readable line plus a structured event for the same fact."""

    ensure_defaults(state)
    state["history"].append(entry)
    state["audit_events"].append(
        {
            "seq": len(state["audit_events"]) + 1,
            "ts": now_iso(),
            "agent": agent or entry.split(" ", 1)[0],
            "action": action,
            "message": entry,
            "detail": detail,
        }
    )
    return state


def update_tasks(state: WorkflowState, tasks: Sequence[str]) -> WorkflowState:
    ensure_defaults(state)
    state["tasks"] = list(tasks)
    append_history(
        state, f"TaskPlanner updated tasks ({len(state['tasks'])}).", agent="TaskPlanner", action="plan"
    )
    return state


def new_artifact(owner: str, content: str) -> Artifact:
    return {"owner": owner, "content": content, "status": "draft", "critic_notes": []}


def add_artifact(state: WorkflowState, artifact: Artifact) -> WorkflowState:
    """One live artifact per owner: a revised draft replaces the previous one."""

    ensure_defaults(state)
    state["artifacts"] = [a for a in state["artifacts"] if a.get("owner") != artifact["owner"]]
    state["artifacts"].append(artifact)
    append_history(
        state, f"{artifact['owner']} produced artifact.", agent=artifact["owner"], action="artifact"
    )
    return state


def request_revision(artifact: Artifact, note: str) -> Artifact:
    updated = dict(artifact)
    updated["status"] = "needs_revision"
    updated["critic_notes"] = [*updated.get("critic_notes", []), note]
    return updated  # type: ignore[return-value]


def approve_artifact(artifact: Artifact) -> Artifact:
    updated = dict(artifact)
    updated["status"] = "approved"
    return updated  # type: ignore[return-value]


def flag_gap(state: WorkflowState, gap: str, *, agent: str = "ComplianceAgent") -> WorkflowState:
    ensure_defaults(state)
    if gap not in state["compliance_gaps"]:
        state["compliance_gaps"].append(gap)
        append_history(state, f"{agent} recorded gap: {gap}", agent=agent, action="gap")
    return state


def flag_human_review(state: WorkflowState, reason: str, *, agent: str) -> WorkflowState:
    ensure_defaults(state)
    if reason not in state["needs_human_review"]:
        state["needs_human_review"].append(reason)
        append_history(
            state, f"{agent} flagged for human review: {reason}", agent=agent, action="human_review"
        )
    return state


def set_documentation(state: WorkflowState, doc: str) -> WorkflowState:
    ensure_defaults(state)
    state["documentation"] = doc
    append_history(
        state,
        "DocumentationAgent synthesized final report.",
        agent="DocumentationAgent",
        action="report",
    )
    return state


def fault_enabled(state: WorkflowState, name: str) -> bool:
    return name in (state.get("inject_faults") or [])

"""Coordinator: intake and scope. Decides what this run is, before any analysis starts."""

from __future__ import annotations

from ai_compliance_agent.config import get_settings
from ai_compliance_agent.controls import SUPPORTED_FRAMEWORK, detect_frameworks, detect_topic
from ai_compliance_agent.llm.client import get_llm, llm_enabled
from ai_compliance_agent.state import WorkflowState, append_history, begin, flag_human_review

AGENT = "Coordinator"


def coordinator(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    request = updated["request"].strip()
    settings = get_settings()

    updated["framework"] = SUPPORTED_FRAMEWORK
    updated["analysis_mode"] = get_llm().model_label if llm_enabled() else "deterministic"
    append_history(
        updated,
        f"Coordinator received request: {request[:80]}",
        agent=AGENT,
        action="intake",
        run_id=updated["run_id"],
        analysis_mode=updated["analysis_mode"],
        tool_transport=settings.tool_transport,
        embedding_provider=settings.embedding_provider,
    )

    _, unsupported = detect_frameworks(request)
    if unsupported:
        note = (
            f"The request mentions {', '.join(unsupported)}, which is not in the control "
            f"catalog. This run reviews against {SUPPORTED_FRAMEWORK} Common Criteria only."
        )
        updated["scope_notes"].append(note)
        flag_human_review(updated, note, agent=AGENT)

    profile = detect_topic(request)
    if profile:
        updated["topic"] = profile.key
        updated["topic_label"] = profile.label
        append_history(
            updated,
            f"Coordinator scoped the review to {profile.label} "
            f"(mandatory controls: {', '.join(profile.control_ids)}).",
            agent=AGENT,
            action="scope",
        )
    else:
        append_history(
            updated,
            "Coordinator found no policy type in the request; scope will come from retrieval.",
            agent=AGENT,
            action="scope",
        )

    if updated.get("inject_faults"):
        append_history(
            updated,
            "Coordinator noted FAULT INJECTION is on for this run: "
            + ", ".join(updated["inject_faults"]),
            agent=AGENT,
            action="fault_injection",
        )
    return updated

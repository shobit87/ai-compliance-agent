"""Compliance Critic: the grounding gate. Nothing unverifiable reaches the report.

Three outcomes:
  revise    findings have unsupported quotes or claims -> back to the Compliance Agent
  replan    verification changed a finding and the plan no longer covers it -> back to
            the Task Planner (one time)
  continue  everything is grounded and covered
"""

from __future__ import annotations

from ai_compliance_agent.config import get_settings
from ai_compliance_agent.state import (
    Artifact,
    WorkflowState,
    append_history,
    approve_artifact,
    begin,
    flag_human_review,
    request_revision,
)

AGENT = "ComplianceCritic"
MAX_REPLANS = 1


def _review_artifact(state: WorkflowState, problems: list[str]) -> None:
    reviewed: list[Artifact] = []
    for artifact in state["artifacts"]:
        if artifact.get("owner") != "DocumentReviewer":
            reviewed.append(artifact)
        elif problems:
            reviewed.append(request_revision(artifact, " ".join(problems)))
        else:
            reviewed.append(approve_artifact(artifact))
    state["artifacts"] = reviewed


def compliance_critic(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    settings = get_settings()
    issues = updated["verification_issues"]
    problems = [issue["message"] for issue in issues]

    if problems and updated["verification_retries"] < settings.max_verification_retries:
        updated["verification_retries"] += 1
        updated["critic_feedback"]["compliance"] = problems
        updated["critic_verdicts"]["compliance"] = "revise"
        _review_artifact(updated, problems)
        append_history(
            updated,
            f"ComplianceCritic rejected the findings (retry {updated['verification_retries']} of "
            f"{settings.max_verification_retries}): " + " ".join(problems),
            agent=AGENT,
            action="reject",
            problems=problems,
        )
        return updated

    if problems:
        # Out of retries: strip what could not be verified and say so. Never pass it on.
        flagged = {issue["control_id"] for issue in issues}
        for finding in updated["compliance_findings"]:
            if finding["control_id"] in flagged:
                finding["evidence"] = [e for e in finding["evidence"] if e.get("grounded")]
                finding["verification"] = "needs_human_review"
                finding["verifier_note"] = "Could not be verified automatically."
        flag_human_review(
            updated,
            "Findings could not be fully verified after retries: " + " ".join(problems),
            agent=AGENT,
        )
        updated["verification_issues"] = []

    updated["critic_feedback"]["compliance"] = []
    _review_artifact(updated, [])

    unplanned = updated["coverage"].get("unplanned", [])
    if unplanned and updated["replan_count"] < MAX_REPLANS:
        updated["replan_count"] += 1
        # Fresh retry budget for the new planning cycle; the counters themselves stay
        # cumulative so the report shows every send-back that happened.
        updated["plan_retry_base"] = updated["plan_retries"]
        updated["implementation_retry_base"] = updated["implementation_retries"]
        updated["critic_feedback"]["planner"] = [
            f"Verification changed the findings. Plan remediation for {', '.join(unplanned)}."
        ]
        updated["critic_feedback"]["implementer"] = []
        updated["critic_verdicts"]["compliance"] = "replan"
        append_history(
            updated,
            "ComplianceCritic sent the run back to the Task Planner: verified findings "
            f"{', '.join(unplanned)} have no remediation in the plan.",
            agent=AGENT,
            action="replan",
        )
        return updated
    if unplanned:
        flag_human_review(
            updated, f"No remediation is planned for {', '.join(unplanned)}.", agent=AGENT
        )

    updated["critic_verdicts"]["compliance"] = "approved"
    gaps = updated["compliance_gaps"]
    if gaps:
        entry = f"ComplianceCritic accepted {len(gaps)} verified gap(s); every quote is grounded in the document."
    elif updated["compliance_findings"]:
        entry = "ComplianceCritic verified no outstanding gaps."
    else:
        entry = "ComplianceCritic had no findings to gate."
    append_history(updated, entry, agent=AGENT, action="approve")
    return updated

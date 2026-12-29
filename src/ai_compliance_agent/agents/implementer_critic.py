"""Implementer Critic: is the plan executable and auditable?

An implementation item an auditor will accept has an owner, a due date inside the SLA for
its severity, evidence to retain and a testable acceptance criterion. Citations must point
at clauses that exist.
"""

from __future__ import annotations

from ai_compliance_agent.config import get_settings
from ai_compliance_agent.controls import CONTROL_INDEX
from ai_compliance_agent.models import SEVERITY_SLA_DAYS
from ai_compliance_agent.rag.corpus import reference_index
from ai_compliance_agent.state import (
    Artifact,
    WorkflowState,
    append_history,
    approve_artifact,
    begin,
    flag_human_review,
    request_revision,
)

AGENT = "ImplementerCritic"
MIN_SECTION_WORDS = 20


def review_implementation(state: WorkflowState) -> list[str]:
    plan = state["implementation_plan"]
    items = plan.get("items", [])
    sections = plan.get("remediation_sections", [])
    findings = {f["control_id"]: f for f in state["compliance_findings"]}
    known_refs = reference_index()
    problems: list[str] = []
    if not items:
        return ["The implementation plan has no items."]

    covered_controls = {item["control_id"] for item in items if item["control_id"]}
    covered_tasks = {item["task_id"] for item in items}
    for task in state["task_plan"]:
        if task["control_ids"]:
            for control_id in task["control_ids"]:
                if control_id not in covered_controls:
                    problems.append(f"Task {task['task_id']} has no implementation item for {control_id}.")
        elif task["task_id"] not in covered_tasks:
            problems.append(f"Task {task['task_id']} has no implementation item.")

    for item in items:
        label = f"{item['task_id']}/{item['control_id'] or 'general'}"
        if item["control_id"] and item["control_id"] not in CONTROL_INDEX:
            problems.append(f"Item {label} names an unknown control.")
        if not item["owner_role"].strip():
            problems.append(f"Item {label} has no owner.")
        if not item["evidence_to_retain"]:
            problems.append(f"Item {label} lists no evidence to retain.")
        if len(item["acceptance_criteria"].strip()) < 15:
            problems.append(f"Item {label} has no testable acceptance criterion.")
        finding = findings.get(item["control_id"])
        if finding and finding["status"] != "met":
            limit = SEVERITY_SLA_DAYS[finding["severity"]]
            if item["due_days"] > limit:
                problems.append(
                    f"Item {label} is due in {item['due_days']} days; "
                    f"{finding['severity']} severity allows {limit}."
                )
        for ref in item["reference_ids"]:
            if ref not in known_refs:
                problems.append(f"Item {label} cites '{ref}', which is not in the clause library.")

    by_control = {section["control_id"]: section for section in sections}
    for control_id, finding in findings.items():
        if finding["status"] == "met" or not state.get("document_text"):
            continue
        section = by_control.get(control_id)
        if section is None:
            problems.append(f"No remediation section was drafted for {control_id}.")
        elif len(section["text"].split()) < MIN_SECTION_WORDS:
            problems.append(f"The remediation section for {control_id} is too thin to adopt.")
    for section in sections:
        for ref in section["reference_ids"]:
            if ref not in known_refs:
                problems.append(f"Section {section['control_id']} cites '{ref}', which is not in the clause library.")
    return problems


def implementer_critic(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    if not updated["implementation_plan"]:
        updated["critic_verdicts"]["implementer"] = "approved"
        append_history(updated, "ImplementerCritic had nothing to review.", agent=AGENT, action="skip")
        return updated

    problems = review_implementation(updated)
    limit = get_settings().max_implementation_retries
    reviewed: list[Artifact] = []

    if not problems:
        updated["critic_feedback"]["implementer"] = []
        updated["critic_verdicts"]["implementer"] = "approved"
        verdict_entry = (
            "ImplementerCritic approved plan (every item has an owner, a due date inside "
            "its SLA, evidence and acceptance criteria)."
        )
    elif updated["implementation_retries"] - updated["implementation_retry_base"] < limit:
        used = updated["implementation_retries"] - updated["implementation_retry_base"]
        updated["implementation_retries"] += 1
        updated["critic_feedback"]["implementer"] = problems
        updated["critic_verdicts"]["implementer"] = "revise"
        verdict_entry = (
            f"ImplementerCritic requested revisions (retry {used + 1} of {limit}): "
            + " ".join(problems)
        )
    else:
        updated["critic_feedback"]["implementer"] = problems
        updated["critic_verdicts"]["implementer"] = "escalated"
        verdict_entry = f"ImplementerCritic escalated after {limit} retries."
        flag_human_review(
            updated,
            f"Implementation plan still fails review after {limit} retries: " + " ".join(problems),
            agent=AGENT,
        )

    for artifact in updated["artifacts"]:
        if artifact.get("owner") != "Implementer":
            reviewed.append(artifact)
        elif problems:
            reviewed.append(request_revision(artifact, " ".join(problems)))
        else:
            reviewed.append(approve_artifact(artifact))
    updated["artifacts"] = reviewed
    append_history(
        updated,
        verdict_entry,
        agent=AGENT,
        action="approve" if not problems else "reject",
        problems=problems,
    )
    return updated

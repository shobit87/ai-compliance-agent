"""Implementer: turns the plan into an owned, dated, evidence-backed implementation plan
and drafts the corrected document, citing the reference clauses it used."""

from __future__ import annotations

from ai_compliance_agent.controls import CONTROL_INDEX, control_to_dict
from ai_compliance_agent.llm import prompts
from ai_compliance_agent.llm.client import get_llm, llm_enabled
from ai_compliance_agent.models import (
    SEVERITY_SLA_DAYS,
    ImplementationItem,
    ImplementationPlan,
    RemediationSection,
)
from ai_compliance_agent.state import (
    WorkflowState,
    add_artifact,
    append_history,
    begin,
    fault_enabled,
    new_artifact,
)
from ai_compliance_agent.tools.gateway import get_gateway

AGENT = "Implementer"
DRAFT_HEADER = "PROPOSED REMEDIATION SECTIONS (draft for owner review)"


def _fetch_references(updated: WorkflowState) -> dict[str, list[dict]]:
    """RAG for drafting: reference clauses for every control that still needs work."""

    open_ids = [f["control_id"] for f in updated["compliance_findings"] if f["status"] != "met"]
    if not open_ids:
        return {}
    calls = [
        (
            "search_references",
            {
                "query": f"{CONTROL_INDEX[cid].name} {' '.join(CONTROL_INDEX[cid].keywords)}",
                "control_id": cid,
                "top_k": 2,
            },
        )
        for cid in open_ids
    ]
    batch = get_gateway().call_many(calls, run_id=updated["run_id"])
    updated["tool_calls"].extend(batch.records)
    return {cid: result.get("hits", []) for cid, result in zip(open_ids, batch.results, strict=True)}


def _deterministic_plan(state: WorkflowState, references: dict[str, list[dict]]) -> ImplementationPlan:
    findings = {f["control_id"]: f for f in state["compliance_findings"]}
    items: list[ImplementationItem] = []
    for task in state["task_plan"]:
        if not task["control_ids"]:
            items.append(
                ImplementationItem(
                    task_id=task["task_id"],
                    control_id="",
                    action=task["title"] + ".",
                    owner_role="Document Owner",
                    evidence_to_retain=["Updated document version", "Review run record"],
                    due_days=14,
                    acceptance_criteria="A new review run shows this observation is resolved.",
                )
            )
            continue
        for control_id in task["control_ids"]:
            control = control_to_dict(CONTROL_INDEX[control_id])
            finding = findings.get(control_id)
            if finding and finding["status"] == "met":
                items.append(
                    ImplementationItem(
                        task_id=task["task_id"],
                        control_id=control_id,
                        action=f"Keep operating evidence for {control['name'].lower()} current.",
                        owner_role=control["owner_role"],
                        evidence_to_retain=control["evidence_examples"],
                        due_days=SEVERITY_SLA_DAYS["low"],
                        acceptance_criteria="Evidence for the last audit period can be produced on request.",
                    )
                )
                continue
            missing = (finding or {}).get("missing_elements") or control["keywords"]
            severity = (finding or {}).get("severity", control["severity"])
            items.append(
                ImplementationItem(
                    task_id=task["task_id"],
                    control_id=control_id,
                    action=f"{control['recommendation']} Close the missing elements: {', '.join(missing)}.",
                    owner_role=control["owner_role"],
                    evidence_to_retain=control["evidence_examples"],
                    due_days=SEVERITY_SLA_DAYS[severity],
                    acceptance_criteria=(
                        f"The policy text covers {', '.join(missing)} and "
                        f"evidence such as {control['evidence_examples'][0]} can be produced."
                    ),
                    reference_ids=[ref["id"] for ref in references.get(control_id, [])],
                )
            )

    sections: list[RemediationSection] = []
    for finding in state["compliance_findings"]:
        if finding["status"] == "met":
            continue
        control_id = finding["control_id"]
        control = CONTROL_INDEX[control_id]
        refs = references.get(control_id, [])
        if refs:
            text = "\n".join(ref["text"] for ref in refs)
        else:
            text = (
                f"{control.objective} {control.recommendation} "
                f"Evidence retained: {', '.join(control.evidence_examples)}."
            )
        sections.append(
            RemediationSection(
                control_id=control_id,
                heading=f"{control_id} {control.name}",
                text=text,
                reference_ids=[ref["id"] for ref in refs],
            )
        )
    return ImplementationPlan(items=items, remediation_sections=sections)


def _llm_plan(state: WorkflowState, references: dict[str, list[dict]]) -> ImplementationPlan:
    control_ids = {cid for task in state["task_plan"] for cid in task["control_ids"]}
    unique_refs = {ref["id"]: ref for refs in references.values() for ref in refs}
    plan, usage = get_llm().complete_structured(
        agent=AGENT,
        system=prompts.IMPLEMENTER_SYSTEM,
        user=prompts.implementer_user(
            state["task_plan"],
            state["compliance_findings"],
            [control_to_dict(CONTROL_INDEX[cid]) for cid in sorted(control_ids) if cid in CONTROL_INDEX],
            [{"id": r["id"], "title": r["title"], "control_ids": r["control_ids"], "text": r["text"]} for r in unique_refs.values()],
            SEVERITY_SLA_DAYS,
            state["critic_feedback"].get("implementer", []),
        ),
        schema=ImplementationPlan,
    )
    state["usage"].append(usage.to_dict())
    return plan


def build_corrected_document(state: WorkflowState, plan: ImplementationPlan) -> str | None:
    """Original text with personal data masked, plus the proposed sections and their sources."""

    text = state.get("document_text")
    if not text:
        return None
    for item in sorted(state["pii_findings"], key=lambda hit: hit["start"], reverse=True):
        text = text[: item["start"]] + f"[REDACTED {item['kind']}]" + text[item["end"] :]
    if not plan.remediation_sections:
        return text.strip()
    parts = [text.strip(), "", DRAFT_HEADER]
    for section in plan.remediation_sections:
        parts.extend(["", section.heading, section.text.strip()])
        if section.reference_ids:
            parts.append(f"[Source: {', '.join(section.reference_ids)}]")
    return "\n".join(parts)


def render_plan(plan: ImplementationPlan, request: str) -> str:
    lines = ["Compliance Implementation Plan", "==============================", f"Request: {request}", ""]
    for item in plan.items:
        label = item.control_id or "General"
        lines.append(f"{item.task_id} / {label}: {item.action}")
        lines.append(f"    Owner: {item.owner_role} | Due in {item.due_days} days")
        lines.append(f"    Evidence to retain: {', '.join(item.evidence_to_retain)}")
        lines.append(f"    Acceptance: {item.acceptance_criteria}")
        if item.reference_ids:
            lines.append(f"    References: {', '.join(item.reference_ids)}")
    lines.append("")
    lines.append("Remediation is tracked to closure and evidence is retained for each item.")
    return "\n".join(lines)


def implementer(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    if not updated["task_plan"]:
        append_history(updated, "Implementer skipped (no tasks).", agent=AGENT, action="skip")
        return updated

    references = _fetch_references(updated)
    use_llm = llm_enabled() and bool(updated["compliance_findings"])
    plan = _llm_plan(updated, references) if use_llm else _deterministic_plan(updated, references)

    if (
        fault_enabled(updated, "implementer_missing_owner")
        and updated["implementation_retries"] == 0
        and updated["replan_count"] == 0
    ):
        victim = next((item for item in plan.items if item.control_id), None)
        if victim:
            victim.owner_role = ""
            victim.evidence_to_retain = []
            append_history(
                updated,
                f"FAULT INJECTED (demo): owner and evidence were blanked on the item for {victim.control_id}.",
                agent=AGENT,
                action="fault_injection",
            )

    updated["implementation_plan"] = plan.model_dump()
    updated["corrected_document"] = build_corrected_document(updated, plan)
    attempt = updated["implementation_retries"] - updated["implementation_retry_base"] + 1
    append_history(
        updated,
        f"Implementer drafted {len(plan.items)} plan item(s) and "
        f"{len(plan.remediation_sections)} remediation section(s) on attempt {attempt}"
        + (" using reviewer feedback." if updated["critic_feedback"].get("implementer") else "."),
        agent=AGENT,
        action="implement",
    )
    return add_artifact(updated, new_artifact(AGENT, render_plan(plan, updated["request"])))

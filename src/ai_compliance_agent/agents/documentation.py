"""Documentation Agent: assembles the final report from state.

The report is assembled, not generated. Every number and quote in it is copied from
verified state, so the report cannot contain something the pipeline did not establish.
"""

from __future__ import annotations

from ai_compliance_agent.rag.session import release_document_retriever
from ai_compliance_agent.state import WorkflowState, begin, now_iso, set_documentation

DISCLAIMER = (
    "This report assists document review. It is not legal advice, an audit opinion or "
    "proof of compliance. Findings need review by a qualified person."
)


def build_report(state: WorkflowState) -> str:
    lines: list[str] = ["# Compliance Review Report", ""]
    lines += [
        f"Run: {state['run_id']}",
        f"Generated: {now_iso()}",
        f"Request: {state['request']}",
        f"Framework: {state['framework']}"
        + (f" | Policy type: {state['topic_label']}" if state.get("topic_label") else ""),
        f"Analysis mode: {state.get('analysis_mode')}",
    ]
    if state.get("original_document_name"):
        lines.append(
            f"Document: {state['original_document_name']} "
            f"(sha256 {str(state.get('document_sha256'))[:16]}..., read via {state.get('extraction_method')})"
        )
    for note in state["scope_notes"]:
        lines.append(f"Scope note: {note}")

    findings = state["compliance_findings"]
    coverage = state["coverage"]
    lines += ["", "## Summary"]
    if findings:
        lines.append(
            f"Compliance score: {state.get('compliance_score')} / 100 "
            "(severity weighted; met = 1, partial = 0.5, gap = 0)"
        )
        lines.append(
            f"Controls assessed: {coverage.get('controls_assessed', len(findings))} "
            f"| met {coverage.get('met', 0)} | partial {coverage.get('partial', 0)} | gap {coverage.get('gap', 0)}"
        )
        lines.append(
            f"Verification: {coverage.get('verified', 0)} verified, {coverage.get('corrected', 0)} corrected, "
            f"{coverage.get('needs_human_review', 0)} for human review"
        )
    else:
        lines.append("No document findings. This run produced a readiness checklist for the controls in scope.")
    lines.append(
        f"Critic loops: plan retries {state['plan_retries']}, implementation retries "
        f"{state['implementation_retries']}, verification retries {state['verification_retries']}, "
        f"replans {state['replan_count']}"
    )

    lines += ["", "## Controls in scope"]
    for item in state["control_scope"]:
        how = item["reason"]
        if item.get("score") is not None:
            how += f", fused score {item['score']} (BM25 rank {item['bm25_rank']}, vector rank {item['vector_rank']})"
        lines.append(f"- {item['control_id']} {item['name']} [{how}]")

    lines += ["", "## Tasks"]
    lines += [f"- {task}" for task in state["tasks"]] or ["- None"]

    lines += ["", "## Approved Artifacts"]
    lines += [f"- {a.get('owner')}: {a.get('status')}" for a in state["artifacts"]] or ["- None"]

    if state.get("document_tone") or state.get("grammar_score") is not None:
        lines += ["", "## Document Quality"]
        lines.append(f"- Tone: {state.get('document_tone')}")
        lines.append(f"- Writing quality score (heuristic): {state.get('grammar_score')}")
        stats = state["document_stats"]
        if stats:
            lines.append(
                f"- Size: {stats.get('words')} words, {stats.get('sentences')} sentences, {stats.get('chunks')} chunks"
            )
            if "ocr_confidence" in stats:
                lines.append(f"- OCR confidence: {stats['ocr_confidence']} (variant {stats.get('ocr_variant')})")

    if findings:
        lines += ["", "## Control Findings"]
        for finding in findings:
            lines.append(
                f"### {finding['control_id']} {finding['control_name']} "
                f"[{finding['severity']}] {finding['status'].upper()}"
            )
            lines.append(finding["finding"])
            for item in finding["evidence"]:
                where = f" (chars {item['start']} to {item['end']})" if item.get("start") is not None else ""
                lines.append(f'- Evidence: "{item["quote"]}"{where}')
            if finding["missing_elements"]:
                lines.append(f"- Missing: {', '.join(finding['missing_elements'])}")
            if finding["status"] != "met":
                lines.append(f"- Recommendation: {finding['recommendation']}")
            lines.append(
                f"- Confidence {finding['confidence']:.2f} | source {finding['source']} "
                f"| verification {finding['verification']}"
                + (f" ({finding['verifier_note']})" if finding.get("verifier_note") else "")
            )
            lines.append("")

    plan_items = state["implementation_plan"].get("items", [])
    if plan_items:
        lines += ["## Implementation Plan"]
        for item in plan_items:
            lines.append(
                f"- {item['task_id']} / {item['control_id'] or 'General'}: {item['action']} "
                f"Owner: {item['owner_role']}. Due in {item['due_days']} days. "
                f"Evidence: {', '.join(item['evidence_to_retain'])}."
                + (f" References: {', '.join(item['reference_ids'])}." if item["reference_ids"] else "")
            )

    if state["pii_findings"]:
        lines += ["", "## Personal Data Observations"]
        lines += [f"- {item['kind']}: {item['masked']}" for item in state["pii_findings"]]

    lines += ["", "## Actions and Approval"]
    approval = state["approval"]
    lines.append(
        f"- Decision: {approval.get('decision', 'none')}"
        + (f" by {approval['approver']}" if approval.get("approver") else "")
        + (f" at {approval['ts']}" if approval.get("ts") else "")
    )
    for ticket in state["tickets"]:
        lines.append(
            f"- {ticket.get('ticket_id')}: {ticket.get('title')} "
            f"(owner {ticket.get('owner_role')}, due {ticket.get('due_date')})"
        )
    for action in state["pending_actions"]:
        lines.append(f"- Proposed, not created: {action['title']}")

    lines += ["", "## Outstanding Gaps"]
    lines += [f"- {gap}" for gap in state["compliance_gaps"]] or ["- None"]

    if state["needs_human_review"]:
        lines += ["", "## Needs Human Review"]
        lines += [f"- {reason}" for reason in state["needs_human_review"]]

    if state["usage"]:
        lines += ["", "## Model Usage"]
        for usage in state["usage"]:
            lines.append(
                f"- {usage['agent']}: {usage['prompt_tokens']} in, {usage['completion_tokens']} out, "
                f"{usage['latency_ms']} ms, attempts {usage['attempts']} ({usage['model']})"
            )

    lines += ["", "## Audit Trail"]
    lines += [f"{n}. {entry}" for n, entry in enumerate(state["history"], start=1)]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


def documentation_agent(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    release_document_retriever(updated["run_id"])
    return set_documentation(updated, build_report(updated))

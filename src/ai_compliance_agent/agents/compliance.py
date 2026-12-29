"""Compliance Agent: the independent second pass (a four-eyes check).

It did not write the findings. It verifies them:
1. every control ID against the authoritative catalog, fetched through the tool gateway;
2. every quote against the document text (grounding);
3. every status against a second method (lexical check for model findings, retrieval for
   lexical findings, plus a model verifier in model mode);
4. that the implementation plan covers every open finding.

When the critic sends work back, this agent repairs what was flagged instead of repeating
itself: unsupported quotes are replaced by real sentences or removed, and a claim that
cannot be supported is replaced by the lexical assessment.
"""

from __future__ import annotations

import math

from ai_compliance_agent import analyzers
from ai_compliance_agent.controls import CONTROL_INDEX, control_search_text
from ai_compliance_agent.llm import prompts
from ai_compliance_agent.llm.client import get_llm, llm_enabled
from ai_compliance_agent.models import ComplianceFinding, Evidence, VerificationBatch
from ai_compliance_agent.rag.session import get_document_retriever
from ai_compliance_agent.state import WorkflowState, append_history, begin, flag_human_review
from ai_compliance_agent.text_utils import (
    locate_quote,
    split_sentences,
    stem_set,
    token_overlap,
    tokenize,
)
from ai_compliance_agent.tools.gateway import get_gateway

AGENT = "ComplianceAgent"
REGROUND_THRESHOLD = 0.6
RELATED_PASSAGE_THRESHOLD = 0.6


def _issue(kind: str, control_id: str, message: str, **extra) -> dict:
    return {"kind": kind, "control_id": control_id, "message": message, **extra}


# ---- repair (runs only after the critic rejected the previous pass) --------------------


def _best_sentence(quote: str, text: str) -> str | None:
    best, best_score = None, 0.0
    for sentence in split_sentences(text):
        score = token_overlap(quote, sentence.text)
        if score > best_score:
            best, best_score = sentence.text, score
    return best if best_score >= REGROUND_THRESHOLD else None


def _replace_with_lexical(finding: ComplianceFinding, text: str, reason: str) -> ComplianceFinding:
    lexical = analyzers.assess_deterministic(text, [CONTROL_INDEX[finding.control_id]])[0]
    if lexical.status == finding.status and lexical.evidence:
        finding.evidence = lexical.evidence
        finding.verification = "needs_human_review"
        finding.verifier_note = f"{reason} The lexical check does support the status; confirm manually."
        return finding
    lexical.source = f"{finding.source} -> corrected by lexical check"
    lexical.confidence = min(lexical.confidence, max(finding.confidence, 0.5))
    lexical.verification = "corrected"
    lexical.verifier_note = f"{reason} Replaced with the lexical assessment."
    return lexical


def _repair(
    findings: list[ComplianceFinding], issues: list[dict], text: str, state: WorkflowState
) -> list[ComplianceFinding]:
    by_control: dict[str, list[dict]] = {}
    for issue in issues:
        by_control.setdefault(issue["control_id"], []).append(issue)

    repaired: list[ComplianceFinding] = []
    for finding in findings:
        problems = by_control.get(finding.control_id, [])
        kinds = {p["kind"] for p in problems}
        if not problems:
            repaired.append(finding)
            continue
        if "unknown_control" in kinds:
            append_history(
                state,
                f"ComplianceAgent removed finding for unknown control '{finding.control_id}'.",
                agent=AGENT,
                action="repair",
            )
            continue

        kept: list[Evidence] = []
        for item in finding.evidence:
            if locate_quote(item.quote, text):
                kept.append(item)
                continue
            replacement = _best_sentence(item.quote, text)
            located = locate_quote(replacement, text) if replacement else None
            if replacement and located:
                kept.append(
                    Evidence(quote=replacement, start=located[0], end=located[1], grounded=True)
                )
                finding.verification = "corrected"
                finding.verifier_note = "A quote was not verbatim; replaced with the matching sentence."
        dropped = len(finding.evidence) - len(kept)
        finding.evidence = kept

        unsupported = finding.status != "gap" and not kept
        if unsupported or "llm_unsupported" in kinds:
            reason = (
                "The claimed evidence is not in the document."
                if unsupported
                else "The independent verifier did not accept the evidence."
            )
            finding = _replace_with_lexical(finding, text, reason)
        append_history(
            state,
            f"ComplianceAgent repaired {finding.control_id}: {dropped} unsupported quote(s) removed, "
            f"status now {finding.status} ({finding.verification}).",
            agent=AGENT,
            action="repair",
        )
        repaired.append(finding)
    return repaired


# ---- verification --------------------------------------------------------------------


def _verify(
    findings: list[ComplianceFinding], catalog: dict[str, dict], text: str, state: WorkflowState
) -> list[dict]:
    issues: list[dict] = []
    lexical_index = analyzers.LexicalIndex.build(text) if text else None
    retriever = None
    if text and state["document_chunks"]:
        retriever = get_document_retriever(
            state["run_id"], state["document_sha256"] or "", state["document_chunks"]
        )

    for finding in findings:
        record = catalog.get(finding.control_id, {})
        if not record.get("found"):
            issues.append(
                _issue("unknown_control", finding.control_id, f"{finding.control_id} is not in the catalog.")
            )
            continue
        if finding.severity != record["severity"]:
            finding.severity = record["severity"]
            finding.verifier_note = "Severity reset to the catalog value."

        clean = True
        for item in finding.evidence:
            located = locate_quote(item.quote, text)
            item.grounded = located is not None
            if located:
                item.start, item.end = located
            else:
                item.start = item.end = None
                clean = False
                issues.append(
                    _issue(
                        "ungrounded_quote",
                        finding.control_id,
                        f"{finding.control_id}: the quote \"{item.quote[:70]}\" is not in the document.",
                    )
                )
        if finding.status != "gap" and not any(item.grounded for item in finding.evidence):
            clean = False
            issues.append(
                _issue(
                    "unsupported_status",
                    finding.control_id,
                    f"{finding.control_id} is marked {finding.status} without any grounded evidence.",
                )
            )
        if not clean or finding.verification != "unverified":
            continue

        control = CONTROL_INDEX[finding.control_id]
        if finding.source == "deterministic":
            # Second method for lexical findings: is there a related passage the sentence
            # level match could have missed?
            if finding.status == "gap" and retriever is not None:
                hits = retriever.search(control_search_text(control), 1)
                if hits:
                    passage = hits[0].text
                    wanted = set(tokenize(" ".join(control.keywords)))
                    overlap = len(wanted & stem_set(passage)) / len(wanted) if wanted else 0.0
                    if overlap >= RELATED_PASSAGE_THRESHOLD / 2:
                        finding.closest_passage = passage[:280]
                    if overlap >= RELATED_PASSAGE_THRESHOLD:
                        finding.verification = "needs_human_review"
                        finding.verifier_note = (
                            "A related passage exists but no single sentence states the control."
                        )
                        continue
        elif lexical_index is not None and finding.status == "gap":
            # Second method for model findings: the lexical check.
            matched, _ = analyzers.match_control(lexical_index, control)
            if len(matched) >= math.ceil(analyzers.MET_THRESHOLD * len(control.keywords)):
                finding.verification = "needs_human_review"
                finding.verifier_note = (
                    "The model reported a gap but the lexical check found: " + ", ".join(matched)
                )
                continue
        finding.verification = "verified"
    return issues


def _llm_verify(findings: list[ComplianceFinding], state: WorkflowState) -> list[dict]:
    """Model mode only: a separate verifier prompt judges the claims that passed grounding."""

    claims = [f for f in findings if f.status != "gap" and any(e.grounded for e in f.evidence)]
    if not claims:
        return []
    chunks = state["document_chunks"]
    wanted = {
        chunk["id"]
        for finding in claims
        for item in finding.evidence
        if item.start is not None
        for chunk in chunks
        if chunk["start"] <= item.start < chunk["end"]
    }
    passages = [{"id": c["id"], "text": c["text"]} for c in chunks if c["id"] in wanted]
    batch, usage = get_llm().complete_structured(
        agent=AGENT,
        system=prompts.VERIFIER_SYSTEM,
        user=prompts.verifier_user([f.model_dump() for f in claims], passages),
        schema=VerificationBatch,
    )
    state["usage"].append(usage.to_dict())
    claimed = {f.control_id for f in claims}
    issues = []
    for verdict in batch.verdicts:
        control_id = verdict.control_id.strip().upper()
        if control_id in claimed and not verdict.supported:
            issues.append(
                _issue(
                    "llm_unsupported",
                    control_id,
                    f"{control_id}: the independent verifier rejected the evidence ({verdict.reason[:120]}).",
                )
            )
    return issues


def _coverage(findings: list[ComplianceFinding], state: WorkflowState) -> dict:
    plan = state["implementation_plan"]
    planned = {item["control_id"] for item in plan.get("items", []) if item["control_id"]}
    sectioned = {section["control_id"] for section in plan.get("remediation_sections", [])}
    open_ids = [f.control_id for f in findings if f.status != "met"]
    unplanned = [cid for cid in open_ids if cid not in planned or cid not in sectioned]
    return {
        "controls_assessed": len(findings),
        "met": sum(1 for f in findings if f.status == "met"),
        "partial": sum(1 for f in findings if f.status == "partial"),
        "gap": sum(1 for f in findings if f.status == "gap"),
        "verified": sum(1 for f in findings if f.verification == "verified"),
        "corrected": sum(1 for f in findings if f.verification == "corrected"),
        "needs_human_review": sum(1 for f in findings if f.verification == "needs_human_review"),
        "plan_items": len(plan.get("items", [])),
        "unplanned": unplanned,
    }


def compliance_agent(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    findings = [ComplianceFinding.model_validate(f) for f in updated["compliance_findings"]]
    text = updated.get("document_text") or ""

    if not findings:
        updated["verification_issues"] = []
        updated["coverage"] = {"controls_assessed": 0, "controls_in_scope": len(updated["control_scope"])}
        append_history(
            updated,
            "ComplianceAgent had no document findings to verify; the output is a readiness checklist.",
            agent=AGENT,
            action="verify",
        )
        return updated

    batch = get_gateway().call_many(
        [("get_control", {"control_id": f.control_id}) for f in findings], run_id=updated["run_id"]
    )
    updated["tool_calls"].extend(batch.records)
    catalog = {f.control_id: result for f, result in zip(findings, batch.results, strict=True)}

    repairing = bool(updated["critic_feedback"].get("compliance"))
    if repairing:
        findings = _repair(findings, updated["verification_issues"], text, updated)

    issues = _verify(findings, catalog, text, updated)
    first_pass = updated["verification_retries"] == 0 and updated["replan_count"] == 0
    if llm_enabled() and first_pass and not repairing and not issues:
        issues.extend(_llm_verify(findings, updated))

    updated["compliance_findings"] = [f.model_dump() for f in findings]
    updated["verification_issues"] = issues
    updated["document_recommendations"] = [f.recommendation for f in findings if f.status != "met"]
    updated["coverage"] = _coverage(findings, updated)
    updated["compliance_score"] = analyzers.compliance_score(updated["compliance_findings"])
    updated["compliance_gaps"] = [
        f"{f.control_id} [{f.severity}] {f.status}: {f.finding}" for f in findings if f.status != "met"
    ]
    for finding in findings:
        if finding.verification == "needs_human_review":
            flag_human_review(
                updated, f"{finding.control_id}: {finding.verifier_note}", agent=AGENT
            )

    coverage = updated["coverage"]
    append_history(
        updated,
        f"ComplianceAgent {'re-verified' if repairing else 'verified'} {len(findings)} finding(s) "
        f"against the catalog and the document: {coverage['verified']} verified, "
        f"{coverage['corrected']} corrected, {coverage['needs_human_review']} for human review, "
        f"{len(issues)} issue(s) open. Score {updated['compliance_score']}.",
        agent=AGENT,
        action="verify",
        issues=[issue["message"] for issue in issues],
    )
    return updated

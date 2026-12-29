"""Document Reviewer: reads the file, selects the controls in scope with hybrid retrieval,
and produces the first-pass assessment with quoted evidence."""

from __future__ import annotations

import hashlib
from pathlib import Path

from ai_compliance_agent import analyzers, ocr
from ai_compliance_agent.config import get_settings
from ai_compliance_agent.controls import (
    CONTROL_INDEX,
    TOPIC_PROFILES,
    control_search_text,
    detect_topic,
)
from ai_compliance_agent.llm.client import get_llm, llm_enabled
from ai_compliance_agent.models import ComplianceFinding, Evidence
from ai_compliance_agent.rag.chunking import chunk_text
from ai_compliance_agent.rag.session import get_document_retriever
from ai_compliance_agent.state import (
    WorkflowState,
    add_artifact,
    append_history,
    begin,
    fault_enabled,
    flag_gap,
    flag_human_review,
    new_artifact,
)
from ai_compliance_agent.text_utils import split_sentences
from ai_compliance_agent.tools.gateway import get_gateway
from ai_compliance_agent.uploads import IMAGE_SUFFIXES

AGENT = "DocumentReviewer"
FABRICATED_QUOTE = "Every change is countersigned by the external auditor before release."
_SMALL_DOCUMENT_CHARS = 15_000


def extract_text(path: Path) -> tuple[str, str, dict]:
    """Return (text, method, details). Raises OcrUnavailableError when OCR is needed but missing."""

    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        result = ocr.ocr_image_file(path)
        return result.text, "ocr-image", {"ocr_confidence": result.mean_confidence, "ocr_variant": result.variant}
    if suffix == ".docx":
        from docx import Document as DocxDocument

        document = DocxDocument(str(path))
        blocks = [p.text for p in document.paragraphs if p.text.strip()]
        for table in document.tables:
            for row in table.rows:
                blocks.append(" | ".join(cell.text.strip() for cell in row.cells))
        for section in document.sections:
            blocks.extend(p.text for p in section.header.paragraphs if p.text.strip())
            blocks.extend(p.text for p in section.footer.paragraphs if p.text.strip())
        return "\n".join(blocks), "docx", {}
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        text = "\n".join(filter(None, (page.extract_text() for page in reader.pages)))
        if len("".join(text.split())) >= 40:
            return text, "pdf-text", {"pages": len(reader.pages)}
        result = ocr.ocr_pdf_file(path)  # no text layer: this is a scan
        return result.text, "ocr-pdf", {
            "pages": result.pages,
            "total_pages": result.total_pages,
            "ocr_confidence": result.mean_confidence,
            "ocr_variant": result.variant,
        }
    return path.read_text(encoding="utf-8", errors="ignore"), "text", {}


def _select_scope(updated: WorkflowState, query: str) -> None:
    """Mandatory controls from the topic profile first, then the best retrieved ones."""

    settings = get_settings()
    scope: list[dict] = []
    profile = next((p for p in TOPIC_PROFILES if p.key == updated.get("topic")), None)
    if profile:
        for control_id in profile.control_ids:
            scope.append(
                {
                    "control_id": control_id,
                    "name": CONTROL_INDEX[control_id].name,
                    "reason": f"profile:{profile.key}",
                    "score": None,
                    "bm25_rank": None,
                    "vector_rank": None,
                }
            )

    result, records = get_gateway().call(
        "search_controls",
        {"query": query[:2000], "top_k": max(settings.rag_top_k_controls, 12)},
        run_id=updated["run_id"],
    )
    updated["tool_calls"].extend(records)
    chosen = {item["control_id"] for item in scope}
    for hit in result.get("hits", []):
        if hit["control_id"] in chosen:
            entry = next(item for item in scope if item["control_id"] == hit["control_id"])
            entry.update(score=hit["score"], bm25_rank=hit["bm25_rank"], vector_rank=hit["vector_rank"])
            continue
        if len(scope) >= settings.rag_top_k_controls or hit["control_id"] not in CONTROL_INDEX:
            continue
        # Agreement filter: a control joins the scope on retrieval alone only when keyword
        # search and vector search both rank it highly. One ranker on its own is too noisy
        # to justify assessing (and scoring) a document against a control.
        ranks = (hit["bm25_rank"], hit["vector_rank"])
        if any(rank is None or rank > settings.rag_agreement_rank for rank in ranks):
            continue
        scope.append(
            {
                "control_id": hit["control_id"],
                "name": hit["name"],
                "reason": "retrieved",
                "score": hit["score"],
                "bm25_rank": hit["bm25_rank"],
                "vector_rank": hit["vector_rank"],
            }
        )
        chosen.add(hit["control_id"])
    updated["control_scope"] = scope
    append_history(
        updated,
        f"DocumentReviewer selected {len(scope)} controls in scope "
        f"({result.get('embedder', '?')} embeddings + BM25): "
        + ", ".join(item["control_id"] for item in scope),
        agent=AGENT,
        action="retrieval",
    )


def _evidence_passages(updated: WorkflowState, controls: list) -> list[dict]:
    """RAG step for model mode: only the chunks retrieved for the controls in scope."""

    chunks = updated["document_chunks"]
    if sum(len(c["text"]) for c in chunks) <= _SMALL_DOCUMENT_CHARS:
        return [{"id": c["id"], "text": c["text"]} for c in chunks]
    retriever = get_document_retriever(updated["run_id"], updated["document_sha256"] or "", chunks)
    wanted: set[str] = set()
    for control in controls:
        for hit in retriever.search(control_search_text(control), get_settings().rag_top_k_chunks):
            wanted.add(hit.id)
    return [{"id": c["id"], "text": c["text"]} for c in chunks if c["id"] in wanted]


def _inject_fabricated_quote(findings: list[ComplianceFinding]) -> str | None:
    """Fault injection (explicit, labelled): make one finding claim support that is not
    in the document, the way a model does when it hallucinates evidence."""

    target = next((f for f in findings if f.status == "gap"), findings[0] if findings else None)
    if target is None:
        return None
    target.status = "met"
    target.finding = f"The document addresses {target.control_name.lower()}."
    target.evidence = [Evidence(quote=FABRICATED_QUOTE, grounded=False)]
    target.missing_elements = []
    target.confidence = 0.9
    return target.control_id


def document_reviewer(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    settings = get_settings()
    request = updated["request"]
    path_value = updated.get("document_path")

    if not path_value:
        append_history(
            updated, "DocumentReviewer skipped (no document supplied).", agent=AGENT, action="skip"
        )
        _select_scope(updated, request)
        return updated

    candidate = Path(path_value)
    if not candidate.exists():
        flag_gap(updated, f"Provided document not found: {candidate.name}", agent=AGENT)
        return updated

    raw = candidate.read_bytes()
    updated["document_sha256"] = hashlib.sha256(raw).hexdigest()
    updated["original_document_name"] = updated.get("original_document_name") or candidate.name
    name = updated["original_document_name"]

    try:
        text, method, details = extract_text(candidate)
    except ocr.OcrUnavailableError as exc:
        flag_gap(updated, f"Could not read {name}: {exc}", agent=AGENT)
        flag_human_review(updated, f"{name} needs OCR, which is unavailable.", agent=AGENT)
        return updated

    # Mask personal data before the text is stored, chunked, logged or sent to a model.
    # Masks keep the original length, so offsets and highlights are unaffected.
    updated["pii_findings"] = analyzers.scan_pii(text)
    text = analyzers.mask_pii(text, updated["pii_findings"])
    updated["document_text"] = text
    updated["extraction_method"] = method
    if not text.strip():
        flag_gap(updated, f"{name} contains no extractable text.", agent=AGENT)
        flag_human_review(updated, f"No text could be extracted from {name}.", agent=AGENT)
        return updated
    if details.get("total_pages", 0) > details.get("pages", 0):
        # Never truncate quietly: a review of part of a document must say so.
        flag_human_review(
            updated,
            f"Only the first {details['pages']} of {details['total_pages']} pages of {name} were read by OCR.",
            agent=AGENT,
        )
    if method.startswith("ocr") and details.get("ocr_confidence", 100) < 60:
        flag_human_review(
            updated,
            f"OCR confidence for {name} is low ({details['ocr_confidence']}); quotes may be misread.",
            agent=AGENT,
        )

    chunks = chunk_text(
        text, max_chars=settings.chunk_max_chars, overlap=settings.chunk_overlap_chars
    )
    updated["document_chunks"] = [chunk.to_dict() for chunk in chunks]
    updated["document_stats"] = {
        "characters": len(text),
        "words": len(text.split()),
        "sentences": len(split_sentences(text)),
        "chunks": len(chunks),
        **details,
    }
    updated["document_tone"] = analyzers.document_tone(text)
    updated["grammar_score"] = analyzers.grammar_score(text)
    append_history(
        updated,
        f"DocumentReviewer read {name} via {method}: {len(text.split())} words, "
        f"{len(chunks)} chunks, {len(updated['pii_findings'])} personal-data item(s).",
        agent=AGENT,
        action="extract",
        sha256=updated["document_sha256"],
    )

    if not updated.get("topic"):
        profile = detect_topic(text[:600])
        if profile:
            updated["topic"], updated["topic_label"] = profile.key, profile.label
            append_history(
                updated,
                f"DocumentReviewer inferred policy type from the document: {profile.label}.",
                agent=AGENT,
                action="scope",
            )

    _select_scope(updated, f"{request}\n{text[:1500]}")
    controls = [CONTROL_INDEX[item["control_id"]] for item in updated["control_scope"]]

    if llm_enabled():
        llm = get_llm()
        passages = _evidence_passages(updated, controls)
        findings, summary, usage, notes = analyzers.assess_with_llm(
            text=text, request=request, controls=controls, passages=passages, llm=llm
        )
        updated["usage"].append(usage.to_dict())
        for note in notes:
            append_history(updated, f"DocumentReviewer: {note}", agent=AGENT, action="guardrail")
        mode = llm.model_label
        updated["analysis_summary"] = summary
    else:
        findings = analyzers.assess_deterministic(text, controls)
        mode = "deterministic"
        updated["analysis_summary"] = None

    if fault_enabled(updated, "fabricated_quote"):
        target = _inject_fabricated_quote(findings)
        if target:
            append_history(
                updated,
                f"FAULT INJECTED (demo): a fabricated quote was attached to {target}.",
                agent=AGENT,
                action="fault_injection",
            )

    updated["compliance_findings"] = [finding.model_dump() for finding in findings]
    updated["document_recommendations"] = [f.recommendation for f in findings if f.status != "met"]
    counts = {s: sum(1 for f in findings if f.status == s) for s in ("met", "partial", "gap")}
    if not updated["analysis_summary"]:
        updated["analysis_summary"] = (
            f"{len(findings)} controls assessed: {counts['met']} met, "
            f"{counts['partial']} partial, {counts['gap']} gap."
        )
    append_history(
        updated,
        f"DocumentReviewer assessed {len(findings)} controls with {mode} mode: "
        f"{counts['met']} met, {counts['partial']} partial, {counts['gap']} gap.",
        agent=AGENT,
        action="assess",
    )

    lines = [f"First-pass review of {name} ({mode})", ""]
    for finding in findings:
        lines.append(f"{finding.control_id} [{finding.severity}] {finding.status.upper()}: {finding.finding}")
        lines.extend(f'    evidence: "{item.quote}"' for item in finding.evidence)
    return add_artifact(updated, new_artifact(AGENT, "\n".join(lines)))

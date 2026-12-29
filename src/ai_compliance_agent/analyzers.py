"""Control assessment engines.

Two interchangeable engines return the same `ComplianceFinding` model:

deterministic  Lexical matching of each control's expected concepts against the document,
               sentence by sentence. Reproducible, offline, used by the test suite. It is
               transparent keyword evidence, not an AI model, and it says so.
llm            A model reads the retrieved passages and returns structured assessments.

Whichever engine runs, three things are never left to a model: the severity (it comes
from the catalog), the location of a quote (computed by the grounding check) and the score.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from ai_compliance_agent.controls import CONTROL_INDEX, Control, control_to_dict
from ai_compliance_agent.llm import prompts
from ai_compliance_agent.llm.client import LLMClient, LLMUsage
from ai_compliance_agent.models import (
    SEVERITY_WEIGHT,
    STATUS_CREDIT,
    ComplianceFinding,
    Evidence,
    LLMAssessmentBatch,
)
from ai_compliance_agent.text_utils import (
    Span,
    locate_quote,
    split_sentences,
    stem_set,
    tokenize,
)

MAX_EVIDENCE_PER_CONTROL = 3
MIN_EVIDENCE_WORDS = 4
# A control counts as met when at least this share of its expected concepts is found.
MET_THRESHOLD = 0.75


# ---------------------------------------------------------------------------------------
# Lexical index of the document
# ---------------------------------------------------------------------------------------


@dataclass
class LexicalIndex:
    """Sentences of the document with their stem sets, computed once per run."""

    text: str
    sentences: list[Span]
    stems: list[set[str]]

    @classmethod
    def build(cls, text: str) -> LexicalIndex:
        sentences = split_sentences(text)
        return cls(text=text, sentences=sentences, stems=[stem_set(s.text) for s in sentences])

    def find_phrase(self, phrase: str) -> Span | None:
        """First sentence that contains every content stem of the phrase."""

        needed = set(tokenize(phrase))
        if not needed:
            return None
        for sentence, stems in zip(self.sentences, self.stems, strict=False):
            # A bare heading such as "Testing" is not evidence that testing is required.
            if len(sentence.text.split()) < MIN_EVIDENCE_WORDS:
                continue
            if needed <= stems:
                return sentence
        return None


def match_control(index: LexicalIndex, control: Control) -> tuple[dict[str, Span], list[str]]:
    matched: dict[str, Span] = {}
    missing: list[str] = []
    for phrase in control.keywords:
        span = index.find_phrase(phrase)
        if span:
            matched[phrase] = span
        else:
            missing.append(phrase)
    return matched, missing


# ---------------------------------------------------------------------------------------
# Deterministic engine
# ---------------------------------------------------------------------------------------


def assess_deterministic(text: str, controls: list[Control]) -> list[ComplianceFinding]:
    index = LexicalIndex.build(text)
    findings: list[ComplianceFinding] = []
    for control in controls:
        matched, missing = match_control(index, control)
        total = len(control.keywords)
        if not matched:
            status = "gap"
            message = f"No text addressing {control.name.lower()} was found."
            confidence = 0.70
        elif len(matched) >= math.ceil(MET_THRESHOLD * total):
            status = "met"
            message = (
                f"The document addresses {control.name.lower()} "
                f"({len(matched)} of {total} expected concepts found)."
            )
            confidence = min(0.95, 0.75 + 0.05 * len(matched))
        else:
            status = "partial"
            message = (
                f"The document mentions {', '.join(matched)} but does not cover "
                f"{', '.join(missing)}."
            )
            confidence = 0.60

        evidence: list[Evidence] = []
        seen: set[int] = set()
        for span in matched.values():
            if span.start in seen:
                continue
            seen.add(span.start)
            evidence.append(Evidence(quote=span.text, start=span.start, end=span.end, grounded=True))
            if len(evidence) == MAX_EVIDENCE_PER_CONTROL:
                break

        findings.append(
            ComplianceFinding(
                control_id=control.control_id,
                control_name=control.name,
                severity=control.severity,  # type: ignore[arg-type]
                status=status,  # type: ignore[arg-type]
                finding=message,
                evidence=evidence,
                missing_elements=missing,
                recommendation=control.recommendation,
                confidence=confidence,
                source="deterministic",
            )
        )
    return findings


# ---------------------------------------------------------------------------------------
# Model engine
# ---------------------------------------------------------------------------------------


def ground_finding(finding: ComplianceFinding, text: str) -> ComplianceFinding:
    """Locate every quote in the document. Quotes that are not there stay ungrounded."""

    for item in finding.evidence:
        located = locate_quote(item.quote, text)
        if located:
            item.start, item.end = located
            item.quote = text[located[0] : located[1]]
            item.grounded = True
        else:
            item.start = item.end = None
            item.grounded = False
    return finding


def assess_with_llm(
    *,
    text: str,
    request: str,
    controls: list[Control],
    passages: list[dict],
    llm: LLMClient,
) -> tuple[list[ComplianceFinding], str, LLMUsage, list[str]]:
    """Returns findings, the model's summary, token usage and notes about discarded output."""

    batch, usage = llm.complete_structured(
        agent="DocumentReviewer",
        system=prompts.REVIEWER_SYSTEM,
        user=prompts.reviewer_user(request, [control_to_dict(c) for c in controls], passages),
        schema=LLMAssessmentBatch,
    )
    by_id = {}
    notes: list[str] = []
    in_scope = {c.control_id for c in controls}
    for assessment in batch.assessments:
        control_id = assessment.control_id.strip().upper()
        if control_id not in in_scope:
            notes.append(f"Discarded model assessment for out-of-scope control '{control_id}'.")
            continue
        by_id.setdefault(control_id, assessment)

    findings: list[ComplianceFinding] = []
    for control in controls:
        assessment = by_id.get(control.control_id)
        if assessment is None:
            notes.append(f"Model returned no assessment for {control.control_id}.")
            findings.append(
                ComplianceFinding(
                    control_id=control.control_id,
                    control_name=control.name,
                    severity=control.severity,  # type: ignore[arg-type]
                    status="gap",
                    finding="The model returned no assessment for this control.",
                    recommendation=control.recommendation,
                    confidence=0.0,
                    source=llm.model_label,
                    verification="needs_human_review",
                    verifier_note="No model assessment was returned.",
                )
            )
            continue
        finding = ComplianceFinding(
            control_id=control.control_id,
            control_name=control.name,
            severity=control.severity,  # type: ignore[arg-type]  # catalog decides, not the model
            status=assessment.status,
            finding=assessment.finding.strip(),
            evidence=[
                Evidence(quote=q.strip())
                for q in assessment.evidence_quotes[:MAX_EVIDENCE_PER_CONTROL]
                if q.strip()
            ],
            missing_elements=[m.strip() for m in assessment.missing_elements if m.strip()],
            recommendation=assessment.recommendation.strip() or control.recommendation,
            confidence=assessment.confidence,
            source=llm.model_label,
        )
        findings.append(ground_finding(finding, text))
    return findings, batch.summary.strip(), usage, notes


# ---------------------------------------------------------------------------------------
# Scoring, quality and PII
# ---------------------------------------------------------------------------------------


def compliance_score(findings: list[dict]) -> float | None:
    """Severity-weighted share of controls addressed. met=1, partial=0.5, gap=0."""

    if not findings:
        return None
    weight_total = sum(SEVERITY_WEIGHT[f["severity"]] for f in findings)
    earned = sum(SEVERITY_WEIGHT[f["severity"]] * STATUS_CREDIT[f["status"]] for f in findings)
    return round(100.0 * earned / weight_total, 1)


def grammar_score(text: str) -> float:
    """Heuristic writing-quality score (0 to 100) from sentence length and capitalisation."""

    words = text.split()
    if not words:
        return 0.0
    sentences = [part.strip() for part in re.split(r"[.!?]+", text) if part.strip()]
    average = len(words) / max(1, len(sentences))
    sentence_penalty = min(max(average - 24.0, 0.0) * 1.5, 35.0)
    capitalization_penalty = min(
        sum(1 for part in sentences if part and not part[0].isupper()) * 3.0, 20.0
    )
    return round(max(0.0, 92.0 - sentence_penalty - capitalization_penalty), 1)


_VAGUE = ("should", "may", "as appropriate", "where possible", "best effort", "try to", "ideally")
_BINDING = ("must", "shall", "is required", "are required", "will")


def document_tone(text: str) -> str:
    """Policies need binding language. Count binding versus hedged wording."""

    lowered = text.lower()
    vague = sum(lowered.count(word) for word in _VAGUE)
    binding = sum(lowered.count(word) for word in _BINDING)
    if binding == 0 and vague == 0:
        return "Neutral (no directive language found)"
    if vague > binding:
        return f"Advisory (hedged wording {vague}, binding wording {binding})"
    return f"Directive (binding wording {binding}, hedged wording {vague})"


_PII_PATTERNS: dict[str, re.Pattern[str]] = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "pan_india": re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"),
    "phone": re.compile(r"(?<![\d-])(?:\+\d{1,3}[\s-]?)?\d{5}[\s-]?\d{5}(?![\d-])"),
    "payment_card": re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),
}


def _luhn_ok(number: str) -> bool:
    digits = [int(ch) for ch in number if ch.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for position, digit in enumerate(reversed(digits)):
        if position % 2 == 1:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0


def _mask(value: str) -> str:
    compact = value.strip()
    if len(compact) <= 4:
        return "*" * len(compact)
    return compact[:2] + "*" * (len(compact) - 4) + compact[-2:]


def scan_pii(text: str) -> list[dict]:
    """Deterministic personal-data scan. Only masked values and offsets are returned.

    The Document Reviewer masks the text with `mask_pii` before it stores or chunks it, so
    the personal data this scan catches never enters the state, the audit record, the logs
    or a model prompt. What the patterns miss (names, addresses) is not masked.
    """

    hits: list[dict] = []
    taken: list[tuple[int, int]] = []
    for kind, pattern in _PII_PATTERNS.items():
        for match in pattern.finditer(text):
            if kind == "payment_card" and not _luhn_ok(match.group(0)):
                continue
            span = (match.start(), match.end())
            if any(span[0] < end and start < span[1] for start, end in taken):
                continue
            taken.append(span)
            hits.append(
                {"kind": kind, "masked": _mask(match.group(0)), "start": span[0], "end": span[1]}
            )
    return sorted(hits, key=lambda item: item["start"])


def mask_pii(text: str, hits: list[dict]) -> str:
    """Replace each hit with its masked value. Same length, so every offset stays valid."""

    for hit in sorted(hits, key=lambda item: item["start"], reverse=True):
        masked = hit["masked"].ljust(hit["end"] - hit["start"], "*")[: hit["end"] - hit["start"]]
        text = text[: hit["start"]] + masked + text[hit["end"] :]
    return text


def catalog_control(control_id: str) -> Control | None:
    return CONTROL_INDEX.get(control_id.strip().upper())

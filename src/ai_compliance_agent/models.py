"""Structured domain models. Agents exchange these, never free text."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Severity = Literal["low", "medium", "high", "critical"]
FindingStatus = Literal["met", "partial", "gap"]
Verification = Literal["unverified", "verified", "corrected", "needs_human_review"]
Priority = Literal["P1", "P2", "P3"]

SEVERITY_WEIGHT: dict[str, int] = {"low": 1, "medium": 2, "high": 3, "critical": 4}
SEVERITY_SLA_DAYS: dict[str, int] = {"critical": 14, "high": 30, "medium": 60, "low": 90}
STATUS_CREDIT: dict[str, float] = {"met": 1.0, "partial": 0.5, "gap": 0.0}


class Evidence(BaseModel):
    """A verbatim quote from the reviewed document, with its location once grounded."""

    quote: str
    start: int | None = None
    end: int | None = None
    grounded: bool = False


class ComplianceFinding(BaseModel):
    """The assessment of one control, traceable to the catalog and to document text."""

    control_id: str
    control_name: str
    severity: Severity
    status: FindingStatus
    finding: str
    evidence: list[Evidence] = Field(default_factory=list)
    missing_elements: list[str] = Field(default_factory=list)
    recommendation: str
    confidence: float = Field(ge=0.0, le=1.0)
    source: str = "deterministic"
    verification: Verification = "unverified"
    verifier_note: str = ""
    closest_passage: str = ""


# ---- What the model is asked to return (kept small on purpose) -------------------------


class LLMControlAssessment(BaseModel):
    control_id: str
    status: FindingStatus
    finding: str
    evidence_quotes: list[str] = Field(default_factory=list)
    missing_elements: list[str] = Field(default_factory=list)
    recommendation: str
    confidence: float = Field(ge=0.0, le=1.0)


class LLMAssessmentBatch(BaseModel):
    summary: str
    assessments: list[LLMControlAssessment]


class PlanTask(BaseModel):
    task_id: str
    title: str
    control_ids: list[str] = Field(default_factory=list)
    priority: Priority
    rationale: str = ""


class TaskPlan(BaseModel):
    tasks: list[PlanTask]


class ImplementationItem(BaseModel):
    task_id: str
    control_id: str
    action: str
    owner_role: str
    evidence_to_retain: list[str] = Field(default_factory=list)
    due_days: int = Field(ge=1, le=365)
    acceptance_criteria: str
    reference_ids: list[str] = Field(default_factory=list)


class RemediationSection(BaseModel):
    control_id: str
    heading: str
    text: str
    reference_ids: list[str] = Field(default_factory=list)


class ImplementationPlan(BaseModel):
    items: list[ImplementationItem]
    remediation_sections: list[RemediationSection] = Field(default_factory=list)


class VerificationVerdict(BaseModel):
    control_id: str
    supported: bool
    reason: str
    corrected_quote: str = ""


class VerificationBatch(BaseModel):
    verdicts: list[VerificationVerdict]


class ApprovalDecision(BaseModel):
    decision: Literal["approve", "reject"]
    approver: str = "unknown"
    note: str = ""

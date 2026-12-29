"""Shared fixtures. Tests run offline: deterministic engine, hashing embeddings, in-process tools."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ["COMPLIANCE_ANALYZER"] = "deterministic"
os.environ["EMBEDDING_PROVIDER"] = "hashing"
os.environ["TOOL_TRANSPORT"] = "inprocess"
for key in ("LLM_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY"):
    os.environ.pop(key, None)

SAMPLES = ROOT / "samples"
WEAK = SAMPLES / "change_policy_weak.txt"
STRONG = SAMPLES / "change_policy_strong.md"
REQUEST = "Review our SOC 2 change management policy"


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path, monkeypatch):
    """Each test gets its own data directory, fresh settings and no model override."""

    from ai_compliance_agent.config import reset_settings_cache
    from ai_compliance_agent.llm.client import set_llm_override

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)  # so a developer's local .env is never picked up
    reset_settings_cache()
    set_llm_override(None)
    yield
    set_llm_override(None)
    reset_settings_cache()


@pytest.fixture
def service():
    from ai_compliance_agent.service import ReviewService

    return ReviewService()


class FakeLLM:
    """Scripted model. Misbehaves on purpose so the guardrails have something to catch."""

    model_label = "fake:model"

    def __init__(self, document: str, *, fabricate: bool = True, bad_citation: bool = True):
        self.document = document
        self.fabricate = fabricate
        self.bad_citation = bad_citation
        self.calls: list[str] = []

    def complete_structured(self, *, agent, system, user, schema):
        from ai_compliance_agent.llm.client import LLMUsage
        from ai_compliance_agent.models import (
            ImplementationPlan,
            LLMAssessmentBatch,
            TaskPlan,
            VerificationBatch,
        )

        self.calls.append(agent)
        usage = LLMUsage(agent=agent, model=self.model_label, prompt_tokens=100, completion_tokens=50, latency_ms=5)
        ids = list(dict.fromkeys(re.findall(r'"control_id": "(CC\d\.\d)"', user)))

        if schema is LLMAssessmentBatch:
            real = "Changes should be approved by the team lead before deployment."
            assessments = []
            for control_id in ids:
                if control_id == "CC8.1":
                    item = dict(status="partial", finding="Approval exists, rollback does not.",
                                evidence_quotes=[real], missing_elements=["rollback"], confidence=0.8)
                elif control_id == "CC7.4" and self.fabricate:
                    item = dict(status="met", finding="Incident response is covered.",
                                evidence_quotes=["Incidents are handled by the 24x7 response team."],
                                missing_elements=[], confidence=0.9)
                else:
                    item = dict(status="gap", finding="Not addressed.", evidence_quotes=[],
                                missing_elements=["everything"], confidence=0.7)
                assessments.append(dict(control_id=control_id, recommendation="Fix it.", **item))
            assessments.append(dict(control_id="CC99.9", status="gap", finding="Invented control.",
                                    evidence_quotes=[], missing_elements=[], recommendation="n/a", confidence=0.5))
            return LLMAssessmentBatch(summary="Fake summary.", assessments=assessments), usage

        if schema is TaskPlan:
            has_feedback = "Reviewer feedback" in user
            open_ids = re.findall(r'"control_id": "(CC\d\.\d)",\s+"control_name": "[^"]+",\s+"severity": "(\w+)",\s+"status": "(?:gap|partial)"', user)
            tasks = [
                dict(task_id=f"T{n}", title=f"Remediate {cid}", control_ids=[cid],
                     priority="P1" if sev in ("high", "critical") else "P2", rationale="because")
                for n, (cid, sev) in enumerate(open_ids, start=1)
            ]
            if not has_feedback:
                tasks = tasks[1:]  # first attempt forgets one finding
            tasks.append(dict(task_id=f"T{len(tasks) + 1}", title="Remove or mask personal data in the document",
                              control_ids=[], priority="P1", rationale="pii"))
            return TaskPlan(tasks=tasks), usage

        if schema is ImplementationPlan:
            has_feedback = "Reviewer feedback" in user
            task_block = user.split("Findings to remediate:")[0]
            pairs = re.findall(r'"task_id": "(T\d+)",\s+"title": "[^"]+",\s+"control_ids": \[\s*(?:"(CC\d\.\d)")?', task_block)
            cite = ["KB-FAKE-99"] if (self.bad_citation and not has_feedback) else []
            items = [
                dict(task_id=tid, control_id=cid or "", action="Do the work.", owner_role="Owner",
                     evidence_to_retain=["Ticket"], due_days=14, acceptance_criteria="Verified by a second reviewer.",
                     reference_ids=cite if cid else [])
                for tid, cid in pairs
            ]
            text = " ".join(["Proposed policy language that states the requirement clearly."] * 4)
            sections = [dict(control_id=cid, heading=f"{cid} section", text=text, reference_ids=[])
                        for _, cid in pairs if cid]
            return ImplementationPlan(items=items, remediation_sections=sections), usage

        if schema is VerificationBatch:
            return VerificationBatch(verdicts=[dict(control_id=c, supported=True, reason="ok") for c in ids]), usage
        raise AssertionError(f"Unexpected schema {schema}")


@pytest.fixture
def fake_llm():
    from ai_compliance_agent.llm.client import set_llm_override

    llm = FakeLLM(WEAK.read_text(encoding="utf-8"))
    set_llm_override(llm)
    return llm

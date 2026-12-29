"""The same graph in model mode, with a scripted model that misbehaves on purpose."""

import pytest

from ai_compliance_agent.llm.client import LLMError, set_llm_override
from conftest import REQUEST, WEAK


def test_model_mode_end_to_end_with_guardrails(service, fake_llm):
    state = service.run(request=REQUEST, document_path=str(WEAK), approval_policy="skip")
    history = " ".join(state["history"])
    by_id = {f["control_id"]: f for f in state["compliance_findings"]}

    assert state["analysis_mode"] == "fake:model"
    assert "CC99.9" not in by_id and "out-of-scope control 'CC99.9'" in history
    assert all(f["severity"] != "" for f in by_id.values())
    assert by_id["CC7.4"]["severity"] == "critical"  # from the catalog, not from the model

    # The hallucinated quote was caught, removed, and the claim replaced.
    assert "ComplianceCritic rejected the findings" in history
    assert by_id["CC7.4"]["status"] == "gap" and by_id["CC7.4"]["verification"] == "corrected"
    assert "24x7 response team" not in state["documentation"].split("## Audit Trail")[0]

    # The real quote survived and is located in the document.
    quote = by_id["CC8.1"]["evidence"][0]
    assert state["document_text"][quote["start"] : quote["end"]] == quote["quote"]

    # Planner forgot a finding, implementer cited a clause that does not exist: both sent back.
    assert "PlannerCritic rejected the plan" in history
    assert "KB-FAKE-99" in history and "ImplementerCritic requested revisions" in history
    assert state["critic_verdicts"]["compliance"] == "approved"
    assert {u["agent"] for u in state["usage"]} >= {"DocumentReviewer", "TaskPlanner", "Implementer"}


def test_model_failure_fails_the_run_instead_of_switching_engines(service):
    class Broken:
        model_label = "broken:model"

        def complete_structured(self, **_):
            raise LLMError("provider unavailable")

    set_llm_override(Broken())
    with pytest.raises(LLMError, match="provider unavailable"):
        service.run(request=REQUEST, document_path=str(WEAK), approval_policy="skip")

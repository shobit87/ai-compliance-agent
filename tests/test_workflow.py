"""End-to-end tests of the graph in deterministic mode."""

import json
from pathlib import Path

import pytest

from ai_compliance_agent.models import ApprovalDecision
from conftest import REQUEST, STRONG, WEAK


def _run(service, **kwargs):
    kwargs.setdefault("request", REQUEST)
    kwargs.setdefault("document_path", str(WEAK))
    return service.run(**kwargs)


def test_review_pauses_for_approval_then_creates_tickets(service):
    events = []
    state = _run(service, approval_policy="manual", on_event=events.append)
    finished = [e["node"] for e in events if e["type"] == "node_finished"]
    assert finished[:3] == ["coordinator", "document_reviewer", "task_planner"]
    assert "documentation_agent" not in finished and not state["tickets"]

    pending = service.pending_interrupt(state["run_id"])
    assert pending["type"] == "approval_request" and len(pending["actions"]) == 5

    state = service.resume(state["run_id"], ApprovalDecision(decision="approve", approver="Shobhit"))
    assert len(state["tickets"]) == 5 and state["approval"]["approver"] == "Shobhit"
    assert all(call["approved_by"] == "Shobhit" for call in state["tool_calls"] if call["access"] == "write")
    assert state["documentation"] and "REM-" in state["documentation"]
    assert state["critic_verdicts"] == {"planner": "approved", "implementer": "approved", "compliance": "approved"}


def test_findings_are_grounded_and_scored(service):
    state = _run(service, approval_policy="skip")
    text = state["document_text"]
    by_id = {f["control_id"]: f for f in state["compliance_findings"]}
    assert state["topic"] == "change_management"
    assert {"CC8.1", "CC3.2", "CC6.1", "CC7.2", "CC7.4"} <= set(by_id)
    assert by_id["CC8.1"]["status"] == "partial" and by_id["CC7.4"]["status"] == "gap"
    for finding in by_id.values():
        assert finding["verification"] == "verified"
        for item in finding["evidence"]:
            assert text[item["start"] : item["end"]] == item["quote"]
    assert 0 < state["compliance_score"] < 40
    assert len(state["pii_findings"]) == 2 and "[REDACTED email]" in state["corrected_document"]
    # Masked at the door: the raw values are nowhere in the state, only same-length masks.
    assert "rahul.verma" not in json.dumps(state, default=str) and "98765 43210" not in json.dumps(state, default=str)
    assert len(text) == len(WEAK.read_text(encoding="utf-8"))


def test_rejection_and_skip_never_run_the_write_tool(service):
    state = _run(service, approval_policy="manual")
    state = service.resume(state["run_id"], ApprovalDecision(decision="reject", approver="Shobhit", note="not now"))
    assert state["tickets"] == [] and state["approval"]["decision"] == "reject"
    assert not [c for c in state["tool_calls"] if c["access"] == "write"]
    assert len(state["pending_actions"]) == 5 and "Proposed, not created" in state["documentation"]

    skipped = _run(service, approval_policy="skip")
    assert skipped["approval"]["decision"] == "skipped" and skipped["tickets"] == []


def test_strong_policy_scores_high_and_needs_no_approval(service):
    state = _run(service, document_path=str(STRONG), approval_policy="manual")
    assert service.pending_interrupt(state["run_id"]) is None
    assert state["compliance_score"] > 80 and state["approval"]["decision"] == "not_required"


def test_corrected_draft_closes_the_gaps_when_reviewed_again(service, tmp_path):
    first = _run(service, approval_policy="skip")
    draft = tmp_path / "corrected.txt"
    draft.write_text(first["corrected_document"], encoding="utf-8")
    second = _run(service, document_path=str(draft), approval_policy="skip")
    assert second["compliance_score"] > first["compliance_score"] + 40


def test_request_without_document_yields_a_readiness_checklist(service):
    state = service.run(request="Create SOC2 change management checklist", approval_policy="skip")
    assert state["compliance_findings"] == [] and len(state["tasks"]) >= 5
    assert "Collect evidence" in state["tasks"][0] and state["documentation"]
    assert "Coordinator received request" in state["history"][0]


def test_unsupported_framework_is_declared_not_guessed(service):
    state = service.run(request="GDPR + HIPAA gap review", approval_policy="skip")
    assert "GDPR" in state["scope_notes"][0] and state["needs_human_review"]


@pytest.mark.parametrize(
    "fault, counter, critic",
    [
        ("planner_drop_task", "plan_retries", "PlannerCritic rejected the plan"),
        ("implementer_missing_owner", "implementation_retries", "ImplementerCritic requested revisions"),
        ("fabricated_quote", "verification_retries", "ComplianceCritic rejected the findings"),
    ],
)
def test_each_critic_catches_its_fault_and_the_loop_repairs_it(service, fault, counter, critic):
    state = _run(service, approval_policy="skip", inject_faults=[fault])
    history = " ".join(state["history"])
    assert "FAULT INJECTED" in history and critic in history
    assert state[counter] == 1
    assert set(state["critic_verdicts"].values()) == {"approved"}
    assert state["needs_human_review"] == []


def test_fabricated_quote_is_removed_and_triggers_a_replan(service):
    state = _run(service, approval_policy="skip", inject_faults=["fabricated_quote"])
    corrected = [f for f in state["compliance_findings"] if f["verification"] == "corrected"]
    assert len(corrected) == 1 and corrected[0]["status"] == "gap" and corrected[0]["evidence"] == []
    assert "countersigned by the external auditor" not in state["documentation"].split("## Audit Trail")[0]
    assert state["replan_count"] == 1
    planned = {item["control_id"] for item in state["implementation_plan"]["items"]}
    assert corrected[0]["control_id"] in planned


def test_loops_are_bounded_and_escalate_to_a_human(service, monkeypatch):
    import importlib

    module = importlib.import_module("ai_compliance_agent.agents.planner_critic")

    monkeypatch.setattr(module, "review_plan", lambda state: ["This plan is never good enough."])
    state = _run(service, approval_policy="skip")
    assert state["plan_retries"] == 2 and state["critic_verdicts"]["planner"] == "escalated"
    assert any("still fails review" in reason for reason in state["needs_human_review"])
    assert state["documentation"]  # the run still finishes and says so


def test_audit_record_is_saved_without_the_document_text(service, tmp_path):
    state = _run(service, approval_policy="skip")
    record = json.loads((Path(tmp_path) / "data" / "runs" / f"{state['run_id']}.json").read_text())
    assert record["document_sha256"] == state["document_sha256"]
    assert "document_text" not in record and "document_chunks" not in record
    assert record["audit_events"][0]["agent"] == "Coordinator"


def test_unknown_fault_and_policy_are_rejected(service):
    with pytest.raises(ValueError):
        service.run(request="x y z", inject_faults=["make_it_crash"])
    with pytest.raises(ValueError):
        service.run(request="x y z", approval_policy="auto")

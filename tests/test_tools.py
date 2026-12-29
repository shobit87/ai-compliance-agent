import pytest

from ai_compliance_agent.config import reset_settings_cache
from ai_compliance_agent.tools.gateway import ApprovalRequired, ToolGateway, ToolNotAllowed

TICKET = {
    "control_id": "CC8.1", "title": "Fix change approval", "severity": "high",
    "owner_role": "Change Manager", "due_days": 30, "description": "d",
}


def test_read_tools_work_without_approval():
    batch = ToolGateway().call_many(
        [("search_controls", {"query": "change approval rollback", "top_k": 3}), ("get_control", {"control_id": "cc8.1"})],
        run_id="r1",
    )
    assert batch.results[0]["hits"][0]["control_id"] == "CC8.1"
    assert batch.results[1]["found"] and batch.results[1]["severity"] == "high"
    assert [r["access"] for r in batch.records] == ["read", "read"]


def test_write_tool_is_blocked_without_a_matching_approval():
    gateway = ToolGateway()
    with pytest.raises(ApprovalRequired) as blocked:
        gateway.call("create_remediation_ticket", TICKET, run_id="r1")
    assert blocked.value.records[0]["ok"] is False  # the refusal itself is audited
    with pytest.raises(ApprovalRequired, match="different run"):
        gateway.call("create_remediation_ticket", TICKET, run_id="r1",
                     approval={"decision": "approve", "approver": "S", "run_id": "other"})
    with pytest.raises(ApprovalRequired):
        gateway.call("create_remediation_ticket", TICKET, run_id="r1",
                     approval={"decision": "reject", "approver": "S", "run_id": "r1"})


def test_approved_write_is_stamped_and_idempotent():
    gateway = ToolGateway()
    approval = {"decision": "approve", "approver": "Shobhit", "run_id": "r1"}
    ticket, records = gateway.call("create_remediation_ticket", TICKET, run_id="r1", approval=approval)
    again, _ = gateway.call("create_remediation_ticket", TICKET, run_id="r1", approval=approval)
    assert ticket["created_now"] is True and again["created_now"] is False
    assert ticket["ticket_id"] == again["ticket_id"] and ticket["approved_by"] == "Shobhit"
    assert records[0]["approved_by"] == "Shobhit"
    assert len(gateway.call("list_tickets", {"run_id": "r1"})[0]["tickets"]) == 1


def test_allowlist_blocks_unknown_and_removed_tools(monkeypatch):
    with pytest.raises(ToolNotAllowed):
        ToolGateway().call("drop_database", {})
    monkeypatch.setenv("TOOL_ALLOWLIST", "search_controls")
    reset_settings_cache()
    with pytest.raises(ToolNotAllowed):
        ToolGateway().call("get_control", {"control_id": "CC8.1"})


def test_the_write_tool_itself_validates_input():
    from ai_compliance_agent.tools import registry

    with pytest.raises(ValueError, match="approved_by"):
        registry.create_remediation_ticket("r", "CC8.1", "t", "high", "o", 30, "d", " ")
    with pytest.raises(ValueError, match="Unknown control"):
        registry.create_remediation_ticket("r", "CC0.0", "t", "high", "o", 30, "d", "S")


@pytest.mark.mcp
def test_same_calls_over_real_mcp_servers(monkeypatch):
    """Starts both MCP servers as subprocesses and talks to them over stdio."""

    monkeypatch.setenv("TOOL_TRANSPORT", "mcp")
    reset_settings_cache()
    gateway = ToolGateway()
    batch = gateway.call_many(
        [("get_control", {"control_id": "CC7.4"}), ("search_references", {"query": "rollback", "control_id": "CC8.1"})],
        run_id="m1",
    )
    assert batch.results[0]["severity"] == "critical"
    assert batch.results[1]["hits"] and all(r["transport"] == "mcp" and r["ok"] for r in batch.records)
    with pytest.raises(ApprovalRequired):
        gateway.call("create_remediation_ticket", TICKET, run_id="m1")
    ticket, _ = gateway.call("create_remediation_ticket", TICKET, run_id="m1",
                             approval={"decision": "approve", "approver": "S", "run_id": "m1"})
    assert ticket["ticket_id"].startswith("REM-")

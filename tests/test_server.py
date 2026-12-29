"""API integration tests through FastAPI's test client (real threads, real graph)."""

import json
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from ai_compliance_agent import server

    return TestClient(server.app)


def _wait(client, run_id, *statuses, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/api/v1/reviews/{run_id}").json()
        if body["status"] in statuses:
            return body
        time.sleep(0.05)
    raise AssertionError(f"run stayed in {body['status']}: {body.get('error')}")


def _start(client, **form):
    form.setdefault("request_text", "Review our SOC 2 change management policy")
    response = client.post("/api/v1/reviews", data=form)
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


def test_probes_ui_and_config(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["checks"]["knowledge_index"] is True
    assert "AI Compliance Agent" in client.get("/").text
    config = client.get("/api/v1/config").json()
    assert config["analysis_mode"] == "deterministic"
    assert {t["name"]: t["access"] for t in config["tools"]}["create_remediation_ticket"] == "write"
    assert client.get("/healthz").headers["x-request-id"]


def test_readyz_reports_not_ready_when_model_mode_has_no_key(client, monkeypatch):
    from ai_compliance_agent.config import reset_settings_cache

    monkeypatch.setenv("COMPLIANCE_ANALYZER", "llm")
    reset_settings_cache()
    response = client.get("/readyz")
    assert response.status_code == 503 and response.json()["checks"]["llm_configured"] is False


def test_full_review_with_events_approval_and_exports(client):
    run_id = _start(client, sample="change_policy_weak.txt", approval_policy="manual")
    body = _wait(client, run_id, "awaiting_approval")
    assert body["pending_approval"]["message"].startswith("Create 5")
    assert body["state"]["compliance_score"] is not None

    with client.stream("GET", f"/api/v1/reviews/{run_id}/events") as stream:
        raw = "".join(stream.iter_text())
    events = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: {\"type\"")]
    assert events[0] == {**events[0], "type": "node_started", "node": "coordinator", "seq": 1}
    assert any(e["type"] == "interrupt" for e in events) and "event: end" in raw

    with client.stream("GET", f"/api/v1/reviews/{run_id}/events", headers={"Last-Event-ID": "3"}) as stream:
        resumed = "".join(stream.iter_text())
    assert "id: 4\n" in resumed and "id: 3\n" not in resumed  # reconnect resumes, no replay

    assert client.get(f"/api/v1/reviews/{run_id}/export").status_code == 409  # not finished yet
    assert client.post(f"/api/v1/reviews/{run_id}/approval", json={"decision": "approve"}).status_code == 400

    approved = client.post(
        f"/api/v1/reviews/{run_id}/approval", json={"decision": "approve", "approver": "Shobhit"}
    )
    assert approved.status_code == 202
    body = _wait(client, run_id, "completed")
    assert len(body["state"]["tickets"]) == 5
    assert client.post(
        f"/api/v1/reviews/{run_id}/approval", json={"decision": "approve", "approver": "Shobhit"}
    ).status_code == 409  # cannot approve twice

    docx = client.get(f"/api/v1/reviews/{run_id}/export?what=report&format=docx")
    pdf = client.get(f"/api/v1/reviews/{run_id}/export?what=draft&format=pdf")
    audit = client.get(f"/api/v1/reviews/{run_id}/export?what=audit&format=json")
    assert docx.content[:2] == b"PK" and pdf.content[:5] == b"%PDF-"
    assert "document_text" not in audit.json() and audit.json()["approval"]["approver"] == "Shobhit"
    assert len(client.get(f"/api/v1/tickets?run_id={run_id}").json()["tickets"]) == 5
    assert client.get("/api/v1/reviews").json()["runs"][0]["run_id"] == run_id


def test_uploads_are_validated(client):
    def post(name, data):
        return client.post(
            "/api/v1/reviews",
            data={"request_text": "Review this policy"},
            files={"document": (name, data, "application/octet-stream")},
        )

    assert post("policy.pdf", b"MZ this is not a pdf").status_code == 400
    assert post("policy.exe", b"MZ").status_code == 400
    assert post("empty.txt", b"").status_code == 400
    ok = post("policy.txt", b"All changes require change approval and testing with a rollback plan.")
    assert ok.status_code == 202
    assert _wait(client, ok.json()["run_id"], "awaiting_approval", "completed")["state"]["document_text"]


def test_bad_requests(client):
    assert client.get("/api/v1/reviews/run-missing").status_code == 404
    assert client.post("/api/v1/reviews", data={"request_text": "Review", "sample": "../pyproject.toml"}).status_code == 400
    assert client.post("/api/v1/reviews", data={"request_text": "Review", "inject_faults": "boom"}).status_code == 400
    assert client.post("/api/v1/reviews", data={"request_text": "x"}).status_code == 422


def test_failed_run_is_reported_not_hidden(client, monkeypatch):
    from ai_compliance_agent.llm.client import LLMError, set_llm_override

    class Broken:
        model_label = "broken:model"

        def complete_structured(self, **_):
            raise LLMError("provider unavailable")

    set_llm_override(Broken())
    run_id = _start(client, sample="change_policy_weak.txt")
    body = _wait(client, run_id, "failed")
    assert "provider unavailable" in body["error"]


def test_retrieval_playground(client):
    body = client.get("/api/v1/controls/search", params={"q": "who approves a change before deployment"}).json()
    assert body["hybrid"][0]["id"] == "CC8.1" and len(body["bm25"]) and len(body["vector"])
    assert len(client.get("/api/v1/controls").json()["controls"]) == 33

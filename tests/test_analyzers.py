from ai_compliance_agent import analyzers
from ai_compliance_agent.controls import (
    CONTROL_INDEX,
    SOC2_CHANGE_MANAGEMENT_CONTROLS,
    SOC2_COMMON_CRITERIA_CONTROLS,
    detect_frameworks,
    detect_topic,
)
from conftest import STRONG, WEAK


def test_soc2_common_criteria_catalog_is_complete_and_unique():
    assert len(SOC2_COMMON_CRITERIA_CONTROLS) == 33
    assert len(CONTROL_INDEX) == 33
    assert {item.control_id for item in SOC2_CHANGE_MANAGEMENT_CONTROLS} == {
        "CC3.2", "CC6.1", "CC7.2", "CC7.4", "CC8.1"
    }


def test_weak_policy_gets_partial_and_gaps_with_real_quotes():
    text = WEAK.read_text(encoding="utf-8")
    findings = {f.control_id: f for f in analyzers.assess_deterministic(text, list(SOC2_CHANGE_MANAGEMENT_CONTROLS))}
    assert findings["CC8.1"].status == "partial"
    assert "rollback" in findings["CC8.1"].missing_elements
    assert findings["CC7.4"].status == "gap" and not findings["CC7.4"].evidence
    for finding in findings.values():
        for item in finding.evidence:
            assert item.grounded and text[item.start : item.end] == item.quote


def test_strong_policy_meets_the_change_management_profile():
    text = STRONG.read_text(encoding="utf-8")
    findings = analyzers.assess_deterministic(text, list(SOC2_CHANGE_MANAGEMENT_CONTROLS))
    assert {f.status for f in findings} == {"met"}


def test_a_bare_heading_is_not_evidence():
    findings = analyzers.assess_deterministic("5. Testing\n6. Rollback\n", [CONTROL_INDEX["CC8.1"]])
    assert findings[0].status == "gap"


def test_score_is_severity_weighted():
    findings = [
        {"severity": "critical", "status": "gap"},
        {"severity": "low", "status": "met"},
        {"severity": "medium", "status": "partial"},
    ]
    assert analyzers.compliance_score(findings) == round(100 * (0 + 1 + 1) / (4 + 1 + 2), 1)
    assert analyzers.compliance_score([]) is None


def test_pii_scan_masks_values_and_checks_card_numbers():
    text = "Mail priya@example.com or call +91 98765 43210. Card 4111 1111 1111 1111, ref 1234 5678 9012 3456."
    hits = analyzers.scan_pii(text)
    kinds = [h["kind"] for h in hits]
    assert kinds.count("email") == 1 and kinds.count("phone") == 1
    assert kinds.count("payment_card") == 1  # the second number fails the Luhn check
    assert all("example.com" not in h["masked"] and "4111 1111" not in h["masked"] for h in hits)


def test_scope_detection():
    assert detect_topic("Review our change management policy").key == "change_management"
    assert detect_topic("General question") is None
    assert detect_frameworks("GDPR and SOC 2 review") == (True, ["GDPR"])

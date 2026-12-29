"""Streamlit front end. A second UI over the same service, useful for quick demos.

    streamlit run src/ai_compliance_agent/streamlit_app.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import streamlit as st  # noqa: E402

from ai_compliance_agent import exports  # noqa: E402
from ai_compliance_agent.models import ApprovalDecision  # noqa: E402
from ai_compliance_agent.service import KNOWN_FAULTS, ReviewService  # noqa: E402
from ai_compliance_agent.uploads import UploadValidationError, validate_upload  # noqa: E402

STATUS_ICON = {"met": "🟢", "partial": "🟠", "gap": "🔴"}


@st.cache_resource
def get_service() -> ReviewService:
    return ReviewService()


def _render_results(state: dict) -> None:
    findings = state["compliance_findings"]
    coverage = state["coverage"]
    cols = st.columns(4)
    cols[0].metric("Compliance score", state.get("compliance_score") or "n/a")
    cols[1].metric("Controls assessed", len(findings))
    cols[2].metric("Gaps", coverage.get("gap", 0))
    cols[3].metric(
        "Critic send backs",
        state["plan_retries"] + state["implementation_retries"]
        + state["verification_retries"] + state["replan_count"],
    )
    for note in state["scope_notes"]:
        st.warning(note)

    tab_findings, tab_plan, tab_draft, tab_audit, tab_report = st.tabs(
        ["Findings", "Plan", "Corrected draft", "Audit trail", "Report"]
    )
    with tab_findings:
        if not findings:
            st.info("No document findings for this run.")
        for finding in findings:
            title = (
                f"{STATUS_ICON[finding['status']]} {finding['control_id']} {finding['control_name']} "
                f"({finding['status']}, {finding['severity']}, {finding['verification']})"
            )
            with st.expander(title, expanded=finding["status"] != "met"):
                st.write(finding["finding"])
                for item in finding["evidence"]:
                    st.info(f"\u201c{item['quote']}\u201d")
                if finding["missing_elements"]:
                    st.caption("Missing: " + ", ".join(finding["missing_elements"]))
                if finding["status"] != "met":
                    st.write(f"**Recommendation.** {finding['recommendation']}")
                if finding.get("verifier_note"):
                    st.caption(finding["verifier_note"])
    with tab_plan:
        st.dataframe(state["task_plan"], hide_index=True)
        st.dataframe(
            state["implementation_plan"].get("items", []), hide_index=True
        )
    with tab_draft:
        draft = state.get("corrected_document")
        if draft:
            st.download_button(
                "Download DOCX",
                exports.corrected_docx_bytes(draft),
                file_name="corrected_document.docx",
            )
            st.text(draft)
        else:
            st.info("No corrected draft for this run.")
    with tab_audit:
        for number, entry in enumerate(state["history"], start=1):
            st.write(f"{number}. {entry}")
    with tab_report:
        report = state.get("documentation")
        if report:
            st.download_button("Download report (PDF)", exports.report_pdf_bytes(report), file_name="report.pdf")
            st.markdown(report)
        else:
            st.info("The report is written after the approval decision.")


def main() -> None:
    st.set_page_config(page_title="AI Compliance Agent", page_icon="✅", layout="wide")
    st.title("AI Compliance Agent")
    st.caption("Nine agents, three critic loops, grounded evidence, human approval before any write.")
    service = get_service()

    with st.form("review"):
        request = st.text_area("Compliance request", "Review our SOC 2 change management policy")
        upload = st.file_uploader(
            "Policy document", type=["pdf", "docx", "txt", "md", "png", "jpg", "jpeg", "tif", "tiff", "bmp"]
        )
        faults = st.multiselect("Demo: inject faults", KNOWN_FAULTS)
        submitted = st.form_submit_button("Run review", type="primary")

    if submitted:
        path = None
        if upload is not None:
            data = upload.getvalue()
            try:
                suffix = validate_upload(upload.name, data)
            except UploadValidationError as exc:
                st.error(str(exc))
                st.stop()
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
                handle.write(data)
                path = handle.name
        try:
            with st.spinner("Agents are working..."):
                state = service.run(
                    request=request,
                    document_path=path,
                    document_name=upload.name if upload else None,
                    approval_policy="manual",
                    inject_faults=list(faults),
                )
        except Exception as exc:  # shown to the user, never swallowed
            st.error(f"Run failed: {exc}")
            st.stop()
        finally:
            if path:
                Path(path).unlink(missing_ok=True)
        st.session_state["run_id"] = state["run_id"]

    run_id = st.session_state.get("run_id")
    if not run_id:
        return
    state = service._finish(run_id)
    pending = service.pending_interrupt(run_id)
    if pending:
        st.subheader(pending["message"])
        for action in pending["actions"]:
            st.write(f"- {action['title']} (owner {action['owner_role']}, due in {action['due_days']} days)")
        approver = st.text_input("Your name (recorded in the audit trail)")
        approve, reject = st.columns(2)
        choice = None
        if approve.button("Approve and create tickets", type="primary", disabled=not approver):
            choice = "approve"
        if reject.button("Reject", disabled=not approver):
            choice = "reject"
        if choice:
            state = service.resume(run_id, ApprovalDecision(decision=choice, approver=approver))
            st.rerun()
    _render_results(state)


if __name__ == "__main__":
    main()

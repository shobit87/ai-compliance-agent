from io import BytesIO

import pytest
from docx import Document

from ai_compliance_agent import exports, ocr
from ai_compliance_agent.uploads import UploadValidationError, validate_upload
from conftest import REQUEST, SAMPLES

REPORT = "# Title\n\n## Section\n- bullet one\n1. numbered\n### Sub\nPlain <b>text</b> & more."


def test_docx_exports_are_real_word_files():
    document = Document(BytesIO(exports.report_docx_bytes(REPORT)))
    texts = [p.text for p in document.paragraphs]
    assert "Title" in texts and "bullet one" in texts and "Plain <b>text</b> & more." in texts
    draft = Document(BytesIO(exports.corrected_docx_bytes("Corrected policy content\nSecond line")))
    assert "Corrected policy content" in " ".join(p.text for p in draft.paragraphs)


def test_pdf_exports_are_real_pdfs():
    from pypdf import PdfReader

    data = exports.report_pdf_bytes(REPORT)
    assert data[:5] == b"%PDF-"
    assert "bullet one" in PdfReader(BytesIO(data)).pages[0].extract_text()
    assert exports.corrected_pdf_bytes("A <tag> & text")[:5] == b"%PDF-"


def test_upload_validation_checks_type_size_and_signature():
    assert validate_upload("policy.txt", b"hello") == ".txt"
    assert validate_upload("scan.PNG", b"\x89PNG\r\n\x1a\n....") == ".png"
    for name, data in [("a.exe", b"x"), ("a.txt", b""), ("a.pdf", b"not pdf"), ("a.docx", b"not zip"),
                       ("a.png", b"GIF89a"), ("a.txt", b"\x00\x01binary")]:
        with pytest.raises(UploadValidationError):
            validate_upload(name, data)
    with pytest.raises(UploadValidationError, match="limit"):
        validate_upload("big.txt", b"a" * (10 * 1024 * 1024 + 1))


needs_tesseract = pytest.mark.skipif(not ocr.ocr_available(), reason="Tesseract is not installed")


@pytest.mark.ocr
@needs_tesseract
def test_scanned_image_is_read_with_ocr():
    result = ocr.ocr_image_file(SAMPLES / "scanned_change_policy.png")
    assert "Change Management Policy" in result.text and result.mean_confidence > 60


@pytest.mark.ocr
@needs_tesseract
def test_scanned_pdf_goes_through_the_whole_workflow(service):
    state = service.run(
        request=REQUEST, document_path=str(SAMPLES / "scanned_change_policy.pdf"), approval_policy="skip"
    )
    assert state["extraction_method"] == "ocr-pdf"
    assert state["document_stats"]["ocr_confidence"] > 60
    assert state["compliance_findings"] and state["compliance_score"] is not None
    text = state["document_text"]
    for finding in state["compliance_findings"]:
        for item in finding["evidence"]:
            assert text[item["start"] : item["end"]] == item["quote"]


def test_missing_tesseract_is_reported_not_hidden(service, monkeypatch):
    monkeypatch.setattr(ocr.shutil, "which", lambda _: None)
    state = service.run(
        request=REQUEST, document_path=str(SAMPLES / "scanned_change_policy.png"), approval_policy="skip"
    )
    assert any("Tesseract" in gap for gap in state["compliance_gaps"])
    assert state["needs_human_review"] and state["compliance_findings"] == []


def test_docx_tables_are_extracted(service):
    state = service.run(
        request="Review this SOC 2 access control policy",
        document_path=str(SAMPLES / "access_policy_partial.docx"),
        approval_policy="skip",
    )
    assert state["extraction_method"] == "docx" and "Payments core | Head of Engineering" in state["document_text"]
    assert state["topic"] == "access_control"


@pytest.mark.ocr
@needs_tesseract
def test_ocr_page_limit_is_reported_not_silent(service, monkeypatch, tmp_path):
    from PIL import Image

    page = Image.open(SAMPLES / "scanned_change_policy.png").convert("RGB")
    two_pages = tmp_path / "two_pages.pdf"
    page.save(two_pages, "PDF", save_all=True, append_images=[page])

    original = ocr.ocr_pdf_file
    monkeypatch.setattr(ocr, "ocr_pdf_file", lambda path: original(path, max_pages=1))
    state = service.run(request=REQUEST, document_path=str(two_pages), approval_policy="skip")
    assert state["compliance_findings"]
    assert any("Only the first 1 of 2 pages" in reason for reason in state["needs_human_review"])

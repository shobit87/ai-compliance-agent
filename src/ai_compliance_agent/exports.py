"""DOCX and PDF exports, generated in memory. Nothing is written to disk."""

from __future__ import annotations

import re
from io import BytesIO
from xml.sax.saxutils import escape

from docx import Document

_NUMBERED = re.compile(r"^\d+\.\s+")


def corrected_docx_bytes(text: str, title: str = "Corrected Compliance Document") -> bytes:
    """A real Word file for the corrected draft (not text saved with a .docx name)."""

    document = Document()
    document.add_heading(title, level=1)
    for block in text.split("\n"):
        cleaned = block.strip()
        if cleaned:
            document.add_paragraph(cleaned)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def report_docx_bytes(report: str) -> bytes:
    """Render the report's light markdown (#, ##, ###, bullets, numbered lines) to Word."""

    document = Document()
    for raw in report.split("\n"):
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("### "):
            document.add_heading(line[4:], level=3)
        elif line.startswith("## "):
            document.add_heading(line[3:], level=2)
        elif line.startswith("# "):
            document.add_heading(line[2:], level=1)
        elif line.startswith("- "):
            document.add_paragraph(line[2:], style="List Bullet")
        elif _NUMBERED.match(line):
            document.add_paragraph(_NUMBERED.sub("", line), style="List Number")
        else:
            document.add_paragraph(line)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def _pdf_story(text: str, *, markdown: bool):
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, Spacer

    styles = getSampleStyleSheet()
    body = ParagraphStyle("Body", parent=styles["BodyText"], fontSize=9.5, leading=13.5, alignment=TA_LEFT)
    bullet = ParagraphStyle("Bullet", parent=body, leftIndent=14, bulletIndent=4)
    headings = {
        1: ParagraphStyle("H1", parent=styles["Heading1"], fontSize=17, spaceAfter=8),
        2: ParagraphStyle("H2", parent=styles["Heading2"], fontSize=13, spaceBefore=10, spaceAfter=4),
        3: ParagraphStyle("H3", parent=styles["Heading3"], fontSize=10.5, spaceBefore=6, spaceAfter=2),
    }
    story = []
    for raw in text.split("\n"):
        line = raw.rstrip()
        if not line.strip():
            story.append(Spacer(1, 4))
            continue
        if markdown and line.startswith("### "):
            story.append(Paragraph(escape(line[4:]), headings[3]))
        elif markdown and line.startswith("## "):
            story.append(Paragraph(escape(line[3:]), headings[2]))
        elif markdown and line.startswith("# "):
            story.append(Paragraph(escape(line[2:]), headings[1]))
        elif markdown and line.startswith("- "):
            story.append(Paragraph(escape(line[2:]), bullet, bulletText="\u2022"))
        else:
            story.append(Paragraph(escape(line), body))
    return story


def _build_pdf(text: str, title: str, *, markdown: bool) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate

    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=title,
        author="AI Compliance Agent",
    )

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillGray(0.45)
        canvas.drawString(18 * mm, 9 * mm, title)
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()

    document.build(_pdf_story(text, markdown=markdown), onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()


def report_pdf_bytes(report: str) -> bytes:
    return _build_pdf(report, "Compliance Review Report", markdown=True)


def corrected_pdf_bytes(text: str) -> bytes:
    return _build_pdf(text, "Corrected Compliance Document", markdown=False)

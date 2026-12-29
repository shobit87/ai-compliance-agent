"""OCR for images and scanned PDFs (Tesseract).

One OCR pass on a raw scan is often poor, so several cheap preprocessing variants are
generated and Tesseract's own word confidence picks the best one before the final read.
If Tesseract is not installed the caller gets a clear error. OCR never fails silently.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from ai_compliance_agent.config import get_settings


class OcrUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True)
class OcrResult:
    text: str
    mean_confidence: float
    variant: str
    pages: int = 1
    total_pages: int = 1


def _tesseract():
    """Import pytesseract and confirm the binary exists."""

    settings = get_settings()
    if not settings.ocr_enabled:
        raise OcrUnavailableError("OCR is disabled (OCR_ENABLED=false).")
    try:
        import pytesseract
    except ImportError as exc:  # pragma: no cover
        raise OcrUnavailableError("pytesseract is not installed.") from exc
    if settings.tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    binary = settings.tesseract_cmd or "tesseract"
    if shutil.which(binary) is None and not Path(binary).exists():
        raise OcrUnavailableError(
            "This file needs OCR but the Tesseract binary was not found. Install Tesseract "
            "and, on Windows, set TESSERACT_CMD to the full path of tesseract.exe."
        )
    return pytesseract


def ocr_available() -> bool:
    try:
        _tesseract()
        return True
    except OcrUnavailableError:
        return False


def _variants(image):
    """Yield (name, image) preprocessing candidates."""

    from PIL import ImageFilter, ImageOps

    gray = ImageOps.grayscale(image.convert("RGB"))
    yield "grayscale", gray
    contrast = ImageOps.autocontrast(gray)
    yield "autocontrast", contrast
    width, height = contrast.size
    if max(width, height) < 2400:
        from PIL import Image

        upscaled = contrast.resize((width * 2, height * 2), Image.LANCZOS)
        yield "upscale-2x", upscaled
        sharp = upscaled.filter(ImageFilter.MedianFilter(size=3)).filter(
            ImageFilter.UnsharpMask(radius=1.4, percent=175, threshold=3)
        )
        yield "upscale-2x-sharpened", sharp
    yield "binarized-165", contrast.point(lambda value: 255 if value > 165 else 0)


def _mean_confidence(pytesseract, image, lang: str) -> float:
    try:
        data = pytesseract.image_to_data(image, lang=lang, output_type=pytesseract.Output.DICT)
    except Exception:
        return -1.0
    values = []
    for raw in data.get("conf", []):
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value >= 0:
            values.append(value)
    return sum(values) / len(values) if values else -1.0


def ocr_pil_image(image) -> OcrResult:
    pytesseract = _tesseract()
    lang = get_settings().ocr_lang
    best_name, best_image, best_score = "original", image, -1.0
    for name, candidate in _variants(image):
        score = _mean_confidence(pytesseract, candidate, lang)
        if score > best_score:
            best_name, best_image, best_score = name, candidate, score
    text = pytesseract.image_to_string(best_image, lang=lang)
    return OcrResult(text=text.strip(), mean_confidence=round(max(best_score, 0.0), 1), variant=best_name)


def ocr_image_file(path: Path) -> OcrResult:
    from PIL import Image

    with Image.open(path) as image:
        image.load()
        return ocr_pil_image(image)


def ocr_pdf_file(path: Path, *, max_pages: int = 25) -> OcrResult:
    """Render each page to an image and OCR it. Used when a PDF has no text layer."""

    import pypdfium2 as pdfium

    _tesseract()
    document = pdfium.PdfDocument(str(path))
    texts: list[str] = []
    confidences: list[float] = []
    variants: list[str] = []
    try:
        total_pages = len(document)
        page_count = min(total_pages, max_pages)
        for index in range(page_count):
            page = document[index]
            image = page.render(scale=2.0).to_pil()
            result = ocr_pil_image(image)
            texts.append(result.text)
            confidences.append(result.mean_confidence)
            variants.append(result.variant)
    finally:
        document.close()
    mean = round(sum(confidences) / len(confidences), 1) if confidences else 0.0
    variant = max(set(variants), key=variants.count) if variants else "none"
    return OcrResult(
        text="\n\n".join(texts).strip(),
        mean_confidence=mean,
        variant=variant,
        pages=len(texts),
        total_pages=total_pages,
    )

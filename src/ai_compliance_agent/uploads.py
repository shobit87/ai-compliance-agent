"""Shared upload validation for the API, Streamlit and the CLI."""

from __future__ import annotations

from pathlib import Path

from ai_compliance_agent.config import get_settings

TEXT_SUFFIXES = {".txt", ".md"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
ALLOWED_SUFFIXES = {".pdf", ".docx"} | TEXT_SUFFIXES | IMAGE_SUFFIXES
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

_IMAGE_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
    ".bmp": (b"BM",),
}


class UploadValidationError(ValueError):
    pass


def validate_upload(filename: str, data: bytes) -> str:
    """Check extension, size and file signature. Returns the normalised suffix.

    The signature check stops a renamed file (say an executable called policy.pdf) from
    reaching a parser.
    """

    suffix = Path(filename).suffix.lower()
    limit = get_settings().max_upload_mb * 1024 * 1024
    if suffix not in ALLOWED_SUFFIXES:
        raise UploadValidationError(
            "Supported file types are PDF, DOCX, TXT, MD and images (PNG, JPG, TIFF, BMP)."
        )
    if not data:
        raise UploadValidationError("The uploaded file is empty.")
    if len(data) > limit:
        raise UploadValidationError(f"The uploaded file exceeds the {limit // (1024 * 1024)} MB limit.")
    if suffix == ".pdf" and not data.startswith(b"%PDF-"):
        raise UploadValidationError("The file extension is PDF but its content is not a PDF.")
    if suffix == ".docx" and not data.startswith(b"PK"):
        raise UploadValidationError("The file extension is DOCX but its content is not a DOCX archive.")
    if suffix in _IMAGE_SIGNATURES and not data.startswith(_IMAGE_SIGNATURES[suffix]):
        raise UploadValidationError(f"The file extension is {suffix} but its content is not that image type.")
    if suffix in TEXT_SUFFIXES and b"\x00" in data[:4096]:
        raise UploadValidationError("The file extension is text but its content is binary.")
    return suffix

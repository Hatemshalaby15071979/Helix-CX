"""Upload validation and text extraction for the ingestion pipeline.

Supported formats and their extractors:

======  =========================================================
TXT     UTF-8 (with BOM) or Windows-1256 fallback
MD      same as TXT
CSV     same as TXT
JSON    same as TXT
PDF     ``pdfminer.six``, page by page
DOCX    ``python-docx``, paragraphs and tables
======  =========================================================

Validation is done on the bytes, not the client's ``Content-Type``: a file
named ``policy.pdf`` that does not start with ``%PDF-`` is rejected even if the
browser claims it is a PDF. Nothing here executes or interprets uploaded
content; extractors only read text.
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# Canonical MIME per accepted suffix.
SUFFIX_MIME: dict[str, str] = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

TEXT_SUFFIXES = frozenset({".txt", ".md", ".markdown", ".csv", ".json"})
ALLOWED_SUFFIXES = frozenset(SUFFIX_MIME)

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"
_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f/\\]+")
_MAX_NAME = 200


class ExtractionError(Exception):
    """The upload cannot be turned into text."""


class UnsupportedFormatError(ExtractionError):
    """Suffix or magic bytes are not an accepted format."""


class FileTooLargeError(ExtractionError):
    """The upload exceeds the size limit."""


@dataclass(frozen=True)
class ValidatedUpload:
    """A file that passed size, suffix and magic-byte checks."""

    safe_name: str
    suffix: str
    mime_type: str
    size: int
    content_hash: str


@dataclass(frozen=True)
class ExtractedDocument:
    """Text extracted from an upload, with page boundaries where available."""

    text: str
    pages: list[tuple[int, str]]
    mime_type: str
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def sanitise_filename(name: str | None) -> str:
    """Strip directories and control characters; never trust the client.

    ``"../../etc/passwd"`` becomes ``"passwd"``. A name that empties out is
    replaced with ``"upload"``. The result is for display only; storage keys
    are generated server-side.
    """
    # Normalise Windows separators before taking the basename: on Linux,
    # ``Path`` treats a backslash as an ordinary character.
    candidate = Path((name or "").replace("\\", "/")).name
    candidate = unicodedata.normalize("NFC", candidate)
    candidate = _UNSAFE_NAME.sub("_", candidate).strip(" .")
    if not candidate:
        return "upload"
    if len(candidate) > _MAX_NAME:
        stem, dot, suffix = candidate.rpartition(".")
        if dot and len(suffix) <= 10:
            candidate = stem[: _MAX_NAME - len(suffix) - 1] + "." + suffix
        else:
            candidate = candidate[:_MAX_NAME]
    return candidate


def _looks_binary(data: bytes) -> bool:
    sample = data[:8192]
    if b"\x00" in sample:
        return True
    # More than 30% non-text control bytes means it is not a text file.
    if not sample:
        return False
    control = sum(1 for b in sample if b < 9 or (13 < b < 32))
    return control / len(sample) > 0.30


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1256"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise UnsupportedFormatError("file is neither valid UTF-8 nor Windows-1256 text")


def validate_upload(data: bytes, filename: str | None) -> ValidatedUpload:
    """Check size, suffix and magic bytes; return the canonical metadata."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise FileTooLargeError(f"file is {len(data)} bytes; the limit is {MAX_UPLOAD_BYTES}")
    if not data:
        raise UnsupportedFormatError("file is empty")

    safe_name = sanitise_filename(filename)
    suffix = Path(safe_name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise UnsupportedFormatError(f"unsupported file type: {suffix or '(none)'}")

    if suffix == ".pdf":
        if not data.startswith(_PDF_MAGIC):
            raise UnsupportedFormatError("file named .pdf does not start with %PDF-")
    elif suffix == ".docx":
        if not data.startswith(_ZIP_MAGIC):
            raise UnsupportedFormatError("file named .docx is not a ZIP container")
    else:
        if _looks_binary(data):
            raise UnsupportedFormatError("text file contains binary data")

    return ValidatedUpload(
        safe_name=safe_name,
        suffix=suffix,
        mime_type=SUFFIX_MIME[suffix],
        size=len(data),
        content_hash=hashlib.sha256(data).hexdigest(),
    )


def _extract_pdf(data: bytes) -> list[tuple[int, str]]:
    try:
        from pdfminer.high_level import extract_pages
        from pdfminer.layout import LTTextContainer
    except ImportError as exc:  # pragma: no cover - dependency is installed
        raise ExtractionError("pdfminer.six is not installed") from exc

    pages: list[tuple[int, str]] = []
    try:
        for page_number, layout in enumerate(extract_pages(io.BytesIO(data)), start=1):
            parts: list[str] = []
            for element in layout:
                if isinstance(element, LTTextContainer):
                    parts.append(element.get_text())
            pages.append((page_number, "".join(parts)))
    except Exception as exc:  # pdfminer raises a variety of parser errors
        raise ExtractionError(f"could not parse PDF: {exc}") from exc
    return pages


def _extract_docx(data: bytes) -> list[tuple[int, str]]:
    try:
        from docx import Document as DocxDocument
    except ImportError as exc:  # pragma: no cover - dependency is installed
        raise ExtractionError("python-docx is not installed") from exc

    try:
        document = DocxDocument(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"could not parse DOCX: {exc}") from exc

    blocks: list[str] = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                blocks.append(" | ".join(cells))
    # DOCX has no fixed pagination; expose the whole document as page 1.
    return [(1, "\n".join(block for block in blocks if block.strip()))]


def extract(data: bytes, upload: ValidatedUpload) -> ExtractedDocument:
    """Extract text from a validated upload."""
    if upload.suffix == ".pdf":
        pages = _extract_pdf(data)
    elif upload.suffix == ".docx":
        pages = _extract_docx(data)
    else:
        pages = [(1, _decode_text(data))]

    # Normalise line endings but keep the text otherwise verbatim.
    pages = [(number, text.replace("\r\n", "\n").replace("\r", "\n")) for number, text in pages]
    combined = "\n\n".join(text for _, text in pages).strip()
    if not combined:
        raise ExtractionError("no text could be extracted from the upload")

    return ExtractedDocument(
        text=combined,
        pages=pages,
        mime_type=upload.mime_type,
        metadata={"filename": upload.safe_name},
    )

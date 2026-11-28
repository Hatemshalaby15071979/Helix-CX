"""Tests for upload validation and TXT/MD/PDF/DOCX extraction."""

from __future__ import annotations

import io

import pytest
from docx import Document as DocxDocument
from reportlab.pdfgen import canvas

from app.services.extraction import (
    ExtractionError,
    FileTooLargeError,
    UnsupportedFormatError,
    extract,
    sanitise_filename,
    validate_upload,
)


def _make_docx(paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    document = DocxDocument()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    if table:
        grid = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                grid.cell(r, c).text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _make_pdf(lines: list[str]) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 750
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 20
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


class TestSanitiseFilename:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("../../etc/passwd.txt", "passwd.txt"),
            ("..\\..\\windows\\system32\\x.txt", "x.txt"),
            ("/absolute/path/report.pdf", "report.pdf"),
            ("", "upload"),
            ("...", "upload"),
        ],
    )
    def test_strips_paths(self, raw: str, expected: str) -> None:
        assert sanitise_filename(raw) == expected

    def test_strips_control_characters(self) -> None:
        assert "\x00" not in sanitise_filename("bad\x00name.txt")

    def test_truncates_long_names(self) -> None:
        name = "a" * 500 + ".txt"
        result = sanitise_filename(name)
        assert len(result) <= 200
        assert result.endswith(".txt")


class TestValidation:
    def test_rejects_unsupported_suffix(self) -> None:
        with pytest.raises(UnsupportedFormatError):
            validate_upload(b"MZ\x90\x00", "payload.exe")

    def test_rejects_empty(self) -> None:
        with pytest.raises(UnsupportedFormatError):
            validate_upload(b"", "empty.txt")

    def test_rejects_oversized(self) -> None:
        with pytest.raises(FileTooLargeError):
            validate_upload(b"a" * (10 * 1024 * 1024 + 1), "big.txt")

    def test_rejects_pdf_without_magic(self) -> None:
        with pytest.raises(UnsupportedFormatError):
            validate_upload(b"not a pdf at all", "fake.pdf")

    def test_rejects_docx_without_zip_magic(self) -> None:
        with pytest.raises(UnsupportedFormatError):
            validate_upload(b"not a zip", "fake.docx")

    def test_rejects_binary_masquerading_as_text(self) -> None:
        with pytest.raises(UnsupportedFormatError):
            validate_upload(b"\x00\x01\x02\x03", "binary.txt")

    def test_accepts_text_and_hashes(self) -> None:
        upload = validate_upload("مرحبا".encode(), "note.txt")
        assert upload.safe_name == "note.txt"
        assert upload.mime_type == "text/plain"
        assert len(upload.content_hash) == 64

    def test_accepts_real_pdf(self) -> None:
        upload = validate_upload(_make_pdf(["hello"]), "doc.pdf")
        assert upload.mime_type == "application/pdf"


class TestTextExtraction:
    def test_txt_utf8(self) -> None:
        data = "سياسة الاسترجاع خلال 14 يومًا.".encode()
        upload = validate_upload(data, "policy.txt")
        extracted = extract(data, upload)
        assert "سياسة الاسترجاع" in extracted.text
        assert extracted.page_count == 1

    def test_txt_utf8_bom(self) -> None:
        data = "\ufeffمرحبا".encode("utf-8")
        upload = validate_upload(data, "bom.txt")
        assert extract(data, upload).text == "مرحبا"

    def test_txt_cp1256_fallback(self) -> None:
        data = "مرحبا بالعالم".encode("cp1256")
        upload = validate_upload(data, "legacy.txt")
        assert "مرحبا" in extract(data, upload).text

    def test_markdown(self) -> None:
        data = "# العنوان\n\nهذا شرح.".encode()
        upload = validate_upload(data, "doc.md")
        extracted = extract(data, upload)
        assert extracted.text.startswith("# العنوان")

    def test_empty_text_is_an_error(self) -> None:
        data = b"   \n\t  "
        upload = validate_upload(data, "blank.txt")
        with pytest.raises(ExtractionError):
            extract(data, upload)


class TestDocxExtraction:
    def test_paragraphs_and_tables(self) -> None:
        data = _make_docx(
            ["سياسة الاسترجاع", "يمكن الإرجاع خلال 14 يومًا."],
            table=[["البند", "المدة"], ["الاسترجاع", "14 يوم"]],
        )
        upload = validate_upload(data, "policy.docx")
        extracted = extract(data, upload)
        assert "سياسة الاسترجاع" in extracted.text
        assert "الاسترجاع | 14 يوم" in extracted.text

    def test_corrupt_docx_is_reported(self) -> None:
        data = b"PK\x03\x04" + b"garbage" * 10
        upload = validate_upload(data, "broken.docx")
        with pytest.raises(ExtractionError):
            extract(data, upload)


class TestPdfExtraction:
    def test_single_page(self) -> None:
        data = _make_pdf(["Refund policy: 14 days", "Cancellation is free"])
        upload = validate_upload(data, "policy.pdf")
        extracted = extract(data, upload)
        assert "Refund policy" in extracted.text
        assert extracted.page_count == 1
        assert extracted.pages[0][0] == 1

    def test_multiple_pages_keep_page_numbers(self) -> None:
        buffer = io.BytesIO()
        pdf = canvas.Canvas(buffer)
        pdf.drawString(72, 750, "Page one")
        pdf.showPage()
        pdf.drawString(72, 750, "Page two")
        pdf.showPage()
        pdf.save()
        data = buffer.getvalue()
        upload = validate_upload(data, "two.pdf")
        extracted = extract(data, upload)
        assert extracted.page_count == 2
        assert [number for number, _ in extracted.pages] == [1, 2]
